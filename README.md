# coffee_tag

[![Publish](https://github.com/Seb-sti1/coffee_tag/actions/workflows/publish.yml/badge.svg)](https://github.com/Seb-sti1/coffee_tag/actions/workflows/publish.yml)
[![PyPI](https://img.shields.io/pypi/v/coffee_tag)](https://pypi.org/project/coffee_tag/)
[![Python](https://img.shields.io/pypi/pyversions/coffee_tag)](https://pypi.org/project/coffee_tag/)
[![License](https://img.shields.io/pypi/l/coffee_tag)](LICENSE)

A coffee machine kiosk running on a Raspberry Pi 4: badge in, brew a coffee on a Jura E6
(through [juracoffeemachine](https://github.com/Seb-sti1/juracoffeemachine)), and pay from a prepaid balance.

## Features

- Login with an RFID/NFC badge or by name, and self-registration.
- Brewing with presets, and a debt ceiling per account.
- Admin screens on the kiosk, with three roles: user, maintainer and owner.
- Email notifications (registration, low balance, date of departure).
- The Jura counters are logged periodically (every weekday during the day, plus once at night).

### Admin web app

Open `http://<pi-address>:8080/login`. It lets you:

- view a dashboard (balances, stock, errors),
- manage users,
- record payments and transfers,
- browse purchases and stock,
- send and resend emails,
- export the database as SQL or CSV.

## Hardware

Components: an NPN transistor, a relay module, a Jura UART connector, a PN532
([Waveshare PN532 NFC HAT](https://www.waveshare.com/wiki/PN532_NFC_HAT#Features)) and a screen.

The PN532 uses I2C mode on GPIO2 (SDA) and GPIO3 (SCL). The screen is powered via 5 V and connected through the DPI video port.

### Jura (UART)

The Jura's TX/RX must be connected to the Pi's RX/TX (crossed). The Jura is believed to use 5 V levels, so in theory a
level shifter is required, but in practice I didn't used one (and it works without). See [this picture of the jura connector](https://github.com/Jutta-Proto/hardware-pi#connecting-a-coffee-maker).

GPIO23 switches the 5 V input of the UART bus. Wiring it is optional because the Jura is already powered. It is used
because it was found to trigger the power-on of the Jura (used to give clean stats at 11 pm).

> Side note: the transistor is probably overkill, but the relay behaved weirdly without it (probably because it is a
> cheap relay).

### Wiring

![schematics.png](docs/schematics.png)

Only the used pins are labelled:

| Usage              | Pin | Left Signal     | Right Signal      | Pin | Usage              |
|--------------------|-----|-----------------|-------------------|-----|--------------------|
|                    | 1   | 3V3 Power       | 5V Power          | 2   | PN532 (red)        |
| PN532 SDA (yellow) | 3   | GPIO2 (SDA1)    | 5V Power          | 4   | Screen (red)       |
| PN532 SCL (green)  | 5   | GPIO3 (SCL1)    | GND               | 6   | Screen (brown)     |
|                    | 7   | GPIO4           | GPIO14 (TXD0)     | 8   | Jura RX (blue)     |
| Jura (black)       | 9   | GND             | GPIO15 (RXD0)     | 10  | Jura TX (brown)    |
|                    | 11  | GPIO17          | GPIO18 (PWM0)     | 12  |                    |
|                    | 13  | GPIO27          | GND               | 14  | PN532 (brown)      |
|                    | 15  | GPIO22          | GPIO23            | 16  | Jura power (white) |
|                    | 17  | 3V3 Power       | GPIO24            | 18  |                    |
|                    | 19  | GPIO10 (MOSI)   | GND               | 20  |                    |
|                    | 21  | GPIO9 (MISO)    | GPIO25            | 22  |                    |
|                    | 23  | GPIO11 (SCLK)   | GPIO8 (CE0)       | 24  |                    |
|                    | 25  | GND             | GPIO7 (CE1)       | 26  |                    |
|                    | 27  | GPIO0 (ID_SD)   | GPIO1 (ID_SC)     | 28  |                    |
|                    | 29  | GPIO5           | GND               | 30  |                    |
|                    | 31  | GPIO6           | GPIO12 (PWM0)     | 32  |                    |
|                    | 33  | GPIO13 (PWM1)   | GND               | 34  |                    |
|                    | 35  | GPIO19 (PCM_FS) | GPIO16            | 36  |                    |
|                    | 37  | GPIO26          | GPIO20 (PCM_DIN)  | 38  |                    |
|                    | 39  | GND             | GPIO21 (PCM_DOUT) | 40  |                    |

## Install

The Pi must run Raspberry Pi OS 64-bit (desktop, Trixie) with a user named `coffee`.

1. In `/boot/firmware/config.txt`, set the following lines and reboot:

   ```
   dtparam=i2c_arm=off
   dtoverlay=i2c1,pins_2_3
   init_uart_clock=16000000
   dtoverlay=miniuart-bt
   dtoverlay=uart0
   gpio=23=op
   enable_uart=1
   ```

2. Install the dependencies:

   ```shell
   sudo apt install -y python3-tk python3-pillow libjpeg-dev sqlite3
   ```
3. Install [pipx](https://github.com/pypa/pipx)
4. Install the app with `pipx install coffee_tag`.
5. Copy [config.template.json](https://github.com/Seb-sti1/coffee_tag/blob/main/config.template.json) to
   `/home/coffee/coffee/config.json` and edit it (every key is documented in the file).
6. Start the app (see [Usage](#usage)), register yourself on the kiosk, then make yourself an owner:

   ```shell
   sqlite3 /home/coffee/coffee/coffee.db "UPDATE users SET permissions='owner' WHERE mail='you@example.com';"
   ```

To upgrade: close the app, copy the database, run `pipx upgrade coffee_tag` and restart the app.

## Usage

Start the app with the command below. After this first run, it starts automatically at boot.

```shell
coffee_tag /home/coffee/coffee/config.json
```

## Where to look when something breaks

- Screen and buttons: [gui.py](https://github.com/Seb-sti1/coffee_tag/blob/main/coffee_tag/gui.py)
- Badge not read: [rfid.py](https://github.com/Seb-sti1/coffee_tag/blob/main/coffee_tag/rfid.py) and
  [pn532/](https://github.com/Seb-sti1/coffee_tag/tree/main/coffee_tag/pn532)
- Coffee flow and notifications
  logic: [coffee.py](https://github.com/Seb-sti1/coffee_tag/blob/main/coffee_tag/coffee.py)
  (then [juracoffeemachine](https://github.com/Seb-sti1/juracoffeemachine) for the brewing itself)
- Accounts, balances and stock: [database.py](https://github.com/Seb-sti1/coffee_tag/blob/main/coffee_tag/database.py)
- Admin web app: [website/](https://github.com/Seb-sti1/coffee_tag/tree/main/coffee_tag/website)
- Emails: [mail/](https://github.com/Seb-sti1/coffee_tag/tree/main/coffee_tag/mail)

## Development

```shell
sudo apt install python3-tk python3-pillow libjpeg-dev
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp config.template.json config.json  # then edit it
python -m coffee_tag config.json --dev --read-only --verbose
```

`--dev` disables the RFID reader and the Jura (badges are typed in the console), `--read-only` protects the database.
`python -m coffee_tag -h` lists the other flags, and `python -m test.mock_app` runs the app with a fake Jura.

Tests run on GitLab. Every commit on the default branch is published to PyPI by GitHub Actions, so remember to bump
the version in `pyproject.toml`.

## Contributing & license

Issues and pull requests are welcome on [GitHub](https://github.com/Seb-sti1/coffee_tag).
See [LICENSE](LICENSE).