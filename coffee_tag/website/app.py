import asyncio
import logging
import os
from datetime import datetime as dt, timezone, timedelta, time
from typing import List, Tuple, Optional

from jinja2 import select_autoescape
from quart import Quart, render_template, redirect, url_for, request, Response
from quart_auth import logout_user, login_required, current_user, QuartAuth, login_user, Unauthorized

from coffee_tag.database import Database, User, SPECIAL_USER
from coffee_tag.mail.email import EmailManager

logger = logging.getLogger(__name__)

# The machine data alert turns to a warning when nothing was received for this long.
MACHINE_STALE_AFTER = timedelta(hours=24)
EPOCH = dt(1970, 1, 1, tzinfo=timezone.utc)


def format_age(delta: timedelta) -> str:
    """Human readable duration: '5 minutes', '3 hours', '2 days'."""
    seconds = max(int(delta.total_seconds()), 0)
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= size:
            n = seconds // size
            return f"{n} {unit}{'s' if n > 1 else ''}"
    return "less than a minute"


def parse_date_params(r) -> Tuple[Optional[dt], Optional[dt]]:
    from_str = r.args.get("from")
    to_str = r.args.get("to")
    try:
        from_date = dt.strptime(from_str, "%Y-%m-%d") if from_str else None
    except ValueError:
        from_date = None
    try:
        to_date = dt.strptime(to_str, "%Y-%m-%d") if to_str else None
    except ValueError:
        to_date = None
    return from_date, to_date


class Website:
    def __init__(self, db: Database, email: EmailManager):
        self.db = db
        self.email = email
        self.app = Quart(__name__)
        self.app.secret_key = os.urandom(24)

        # autoescape files by default
        self.app.jinja_env.autoescape = select_autoescape(
            enabled_extensions=('html', 'xml', 'jinja'),
        )
        # cookie_secure=False allow authentication to work on non local ips
        self.auth_manager = QuartAuth(self.app, cookie_secure=False)

        self.app.add_url_rule("/", view_func=self.index)
        self.app.add_url_rule("/login", view_func=self.login, methods=["GET", "POST"])
        self.app.add_url_rule("/logout", view_func=self.logout)
        self.app.add_url_rule("/admin", view_func=login_required(self.admin), methods=["GET", "POST"])
        self.app.add_url_rule("/user", view_func=login_required(self.user))
        self.app.add_url_rule("/api/user_data/<int:user_id>", view_func=self.api_user_data)
        self.app.add_url_rule("/api/last_coffee/<badge>", view_func=self.api_last_coffee)
        self.app.add_url_rule("/export_sql", view_func=login_required(self.export_sql))
        self.app.add_url_rule("/export_csv", view_func=login_required(self.export_csv))
        self.app.register_error_handler(Unauthorized, f=lambda _: redirect(url_for("login")))

    def check_is_admin(self):
        if current_user is None:
            return redirect(url_for("login"))
        user = self.db.get_user_by_id(int(current_user.auth_id))
        if user is None:
            return redirect(url_for("login"))
        if user.permissions != "owner":
            return "Forbidden", 403
        return user

    async def index(self):
        total_coffees = self.db.get_total_number_of_coffees()
        last_coffee_totals = self.db.get_last_ten_weeks_coffees()
        return await render_template("index.html.jinja",
                                     total_coffees=total_coffees,
                                     last_coffee_totals=last_coffee_totals)

    async def login(self):
        if request.method == "POST":
            form = await request.form
            username = form.get("mail")
            password = form.get("password")
            user = await self.db.auth_user(username, password)
            if user is not None:
                login_user(user)
                return redirect(url_for("admin" if user.permissions == "owner" else "user"))
        return await render_template("login.html")

    async def logout(self):
        logout_user()
        return redirect(url_for("index"))

    def build_dashboard(self) -> dict:
        now = dt.now()

        # Machine data freshness
        last_sync = self.db.get_last_machine_sync()
        if last_sync is None:
            machine = {"age": None, "stale": True}
        else:
            age = now - dt.strptime(last_sync, "%Y-%m-%d %H:%M:%S")
            machine = {"age": format_age(age), "stale": age > MACHINE_STALE_AFTER}

        # Balance sheet
        clients = self.db.get_client_balance_summary()
        bank = self.db.get_special_account_balance("bank")
        cash = self.db.get_special_account_balance("cash")
        net_client = round(clients["credit_total"] + clients["debt_total"], 2)
        balance_sheet = {**clients,
                         "net_client": net_client,
                         "bank": bank,
                         "cash": cash,
                         "loss": self.db.get_special_account_balance("loss"),
                         "surplus": round(bank + cash + net_client, 2)}

        # Stolen and miscounted coffees, overall and over the last 30 days.
        errors = {}
        for scope, since in (("total", EPOCH), ("recent", now - timedelta(days=30))):
            errors[f"stolen_{scope}"], errors[f"miscount_{scope}"] = self.db.get_stolen_miscount(since, now)

        return {
            "machine": machine,
            "email_failures": sum(1 for log in self.db.get_email_logs(EPOCH, now, limit=10) if log[8] != 1),
            "errors": errors,
            "price": self.db.config.price,
            "bilan": balance_sheet,
            "expense_income": self.db.get_expense_income_intervals(),
            "leaving": [(str(u), u.date_of_departure.strftime("%Y-%m-%d"), u.get_user_balance())
                        for u in self.db.get_users_leaving(0, 30)],
            "new_users": [(str(u), u.creation_date.strftime("%Y-%m-%d"))
                          for u in self.db.get_recent_users(30, clients_only=True)],
        }

    async def admin(self):
        user = self.check_is_admin()
        if type(user) != User:
            return user
        returned_form_values = {}
        if request.method == "POST":
            form = await request.form
            form_type = form.get("type")
            if form_type == "add_transfer":
                form_userid = form.get("user", type=int)
                form_date = form.get("date", default=dt.now(), type=dt.fromisoformat)
                form_credit = form.get("credit", type=float)
                form_type_userid = form.get("transfer_type", type=lambda v: int(SPECIAL_USER[v]))
                form_dir = form.get("direction", default=False,
                                    type=lambda v: v if v in ["u2is_to_client", "client_to_u2is"] else None)
                form_quantity = form.get("quantity", type=float)
                form_price = form.get("price", type=float)
                form_stock_quantity = form.get("stock_quantity", type=float)
                form_stock_uncertainty = form.get("stock_uncertainty", type=float)
                if form_userid is not None and form_credit is not None \
                        and form_type_userid is not None and form_dir is not None:
                    logger.info(f"Adding new transfer {form_userid} {form_date} {form_credit} {form_type} {form_dir}.")
                    from_id = form_type_userid if form_dir == "u2is_to_client" else form_userid
                    to_id = form_userid if form_dir == "u2is_to_client" else form_type_userid
                    returned_form_values["add_transfer"] = self.db.register_new_transfer(from_id, to_id,
                                                                                         form_date, form_credit,
                                                                                         form_quantity, form_price,
                                                                                         form_stock_quantity,
                                                                                         form_stock_uncertainty)
                else:
                    returned_form_values["add_transfer"] = False
            elif form_type == "remove_transfer":
                form_transfer_id = form.get("transfer", type=int)
                if form_transfer_id is None:
                    returned_form_values["remove_transfer"] = False
                else:
                    logger.info(f"Removing transfer {form_transfer_id}")
                    returned_form_values["remove_transfer"] = self.db.delete_transfer(form_transfer_id)
            if form_type == "add_stock":
                form_date = form.get("date", default=dt.now(), type=dt.fromisoformat)
                form_stock_quantity = form.get("stock_quantity", type=float)
                form_stock_uncertainty = form.get("stock_uncertainty", type=float)
                if form_date is not None and form_stock_quantity is not None and form_stock_uncertainty is not None:
                    returned_form_values["add_stock"] = self.db.register_new_stock(form_date,
                                                                                   form_stock_quantity,
                                                                                   form_stock_uncertainty)
                else:
                    returned_form_values["add_stock"] = False
            elif form_type == "remove_stock":
                form_stock_id = form.get("stock", type=int)
                if form_stock_id is None:
                    returned_form_values["remove_stock"] = False
                else:
                    logger.info(f"Removing stock {form_stock_id}")
                    returned_form_values["remove_stock"] = self.db.delete_stock(form_stock_id)
            elif form_type == "resend_email":
                form_email_id = form.get("email", type=int)
                returned_form_values["resend_email"] = form_email_id is None
                if form_email_id is not None:
                    returned_form_values["resend_email"] = True
                    asyncio.get_event_loop().create_task(self.email.resend_email(self.db, form_email_id))
            elif form_type == "send_email":
                form_subject = form.get("subject", type=str)
                form_content = form.get("content", type=str)
                form_ids: List[int] = form.getlist("ids", int)
                if form_subject is None or form_content is None or len(form_ids) == 0:
                    returned_form_values["send_email"] = False
                else:
                    async def _send_all():
                        for user_id in form_ids:
                            recipient = self.db.get_user_by_id(user_id)
                            if recipient is None:
                                logger.error("Recipient does not exists anymore.")
                            else:
                                self.email.generic_notification(recipient, form_subject, form_content)

                    asyncio.get_event_loop().create_task(_send_all())
                    returned_form_values["send_email"] = True

        # get the selected period
        from_date, to_date = parse_date_params(request)
        from_date = dt.combine((from_date or dt.now() - timedelta(weeks=4)), time())
        to_date = dt.combine((to_date or dt.now()), time(23, 59, 59))
        return await render_template("admin.html.jinja",
                                     user=current_user,
                                     users=self.db.get_users_balance(),
                                     transfers=self.db.get_transfers(from_date, to_date),
                                     default_stock_uncertainty=self.db.config.default_stock_uncertainty,
                                     emails=self.db.get_email_logs(from_date, to_date),
                                     daily_counts=self.db.get_daily_counts(from_date, to_date),
                                     error_counts=self.db.get_error_counts(from_date, to_date),
                                     purchases=self.db.get_purchases(from_date, to_date),
                                     stocks=self.db.get_stocks(from_date, to_date),
                                     **self.db.get_stock_estimates(),
                                     dashboard=self.build_dashboard(),
                                     filter_from=from_date.strftime("%Y-%m-%d"),
                                     filter_to=to_date.strftime("%Y-%m-%d"),
                                     returned_form_values=returned_form_values)

    async def export_sql(self):
        user = self.check_is_admin()
        if type(user) != User:
            return user
        return Response(
            self.db.export(),
            mimetype='text/plain',
            headers={"Content-Disposition": f"attachment;filename=coffee{dt.now().date().isoformat()}.sql"}
        )

    async def export_csv(self):
        user = self.check_is_admin()
        if type(user) != User:
            return user
        return Response(
            self.db.export_csv(),
            mimetype='text/plain',
            headers={"Content-Disposition": f"attachment;filename=coffee{dt.now().date().isoformat()}.csv"}
        )

    async def user(self):
        return "Not Implemented", 501
        # return await render_template("user.html", user=current_user)

    async def api_user_data(self, user_id):
        if request.authorization:
            user = await self.db.auth_user(request.authorization.username, request.authorization.password)
            if user is not None:
                if user.user_id == user_id or user.permissions == "owner":
                    query = self.db.get_user_by_id(user_id)
                    if query is not None:
                        last_coffee = query.get_last_coffee()
                        return {
                            "user_id": user_id,
                            "name": query.name,
                            "surname": query.surname,
                            "last_coffee_date": None if last_coffee is None else last_coffee.date,
                            "balance": -query.get_user_balance()
                        }, 200
                    else:
                        return "Not found", 404
                else:
                    return "Wrong username or password", 403
            else:
                return "Wrong username or password", 401
        return "You need to authenticate your request", 401

    async def api_last_coffee(self, badge):
        if request.authorization:
            user = await self.db.auth_user(request.authorization.username, request.authorization.password)
            if user is not None:
                if user.permissions == "owner":
                    query = self.db.get_user_by_rfid(badge)
                    if query is not None:
                        last_coffee = query.get_last_coffee()
                        return {
                            "user_id": query.user_id,
                            "name": query.name,
                            "surname": query.surname,
                            "last_coffee_date": None if last_coffee is None else last_coffee.date,
                            "balance": -query.get_user_balance()
                        }, 200
                    else:
                        return "Not found", 404
                else:
                    return "Wrong username or password", 403
            else:
                return "Wrong username or password", 401
        return "You need to authenticate your request", 401

    def start(self):
        asyncio.run(self.app.run_task(host="0.0.0.0", port=8080))
