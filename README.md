# Binance Top Gainers Email Alert Bot

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Binance](https://img.shields.io/badge/Binance-Spot%20API-F0B90B?style=for-the-badge&logo=binance&logoColor=000000)](https://www.binance.com/)
![CLI](https://img.shields.io/badge/Interface-CLI%20%2F%20Terminal-0A84FF?style=for-the-badge)
![Email Alerts](https://img.shields.io/badge/Alerts-Email%20Only-D14836?style=for-the-badge&logo=gmail&logoColor=white)

A lightweight terminal bot that watches Binance Spot USDT pairs in real time, keeps the top X gainers ranked by 24h percentage change, and sends an instant email whenever the membership of that list changes.

## Features

- Polls Binance public 24h ticker data every 1 second.
- Filters Spot markets to USDT pairs only.
- Sorts by 24h price change percentage and keeps the top X coins.
- Detects when a coin enters or leaves the top list.
- Sends email alerts with coin name, 24h gain, current price, and 24h volume.
- Uses exponential backoff so the bot keeps running through network issues and Binance throttling.
- Runs entirely in the terminal with clean status logs.

## How It Works

```mermaid
flowchart LR
	 A[Binance 24h Ticker] --> B[Filter USDT Spot Pairs]
	 B --> C[Sort by 24h % Gain]
	 C --> D[Keep Top X]
	 D --> E{List Changed?}
	 E -- Yes --> F[Send SMTP Email]
	 E -- No --> G[Wait 1 Second]
	 F --> G
	 G --> A
```

## About the Binance API Endpoint

The bot relies on the public Binance [24hr Ticker Price Change Statistics](https://binance-docs.github.io/apidocs/spot/en/#24hr-ticker-price-change-statistics) endpoint:
`https://api.binance.com/api/v3/ticker/24hr`

This endpoint provides a rolling 24-hour window of price changes, trading volumes, and current prices for every active pair on the exchange. Importantly, this endpoint is **public**, meaning:
- You **do not** need a Binance account to run this bot.
- You **do not** need a Binance API Key or Secret.
- There is no risk to your exchange account because the bot requires no trading permissions.

The bot simply pulls the raw JSON data from this URL, filters out anything that isn't a Spot USDT pair, and evaluates the `priceChangePercent` field to determine the top gainers locally on your machine.

## Latency and Delays

This bot is designed to be fast, but it is bound by network and fundamental protocol limits. If you are using this for trading, keep the following delays in mind (from a market event to your phone buzzing):

1. **Polling Delay (0.0s - 1.0s)**: The bot fetches new data based on the `POLL_INTERVAL_SECONDS` setting. At a 1-second interval, there is an up to 1-second delay before the script pulls the latest snapshot containing the newly pumped coin.
2. **Binance API Latency (~100ms - 500ms)**: The time it takes for your machine/VPS to request the rolling 24h ticker data from Binance and receive the full JSON payload. Hosting your VPS closer to Binance's primary edge endpoints can reduce this slightly.
3. **Processing Delay (< 10ms)**: Parsing the JSON, filtering, and sorting the data locally is practically instantaneous.
4. **SMTP Email Sending Delay (~1.0s - 3.0s)**: When the bot detects a list change, it establishes a secure connection to the SMTP server (e.g., smtp.gmail.com), authenticates, and transmits the message. Because this requires establishing an SSL/TLS handshake over the internet, it typically takes 1 to 3 seconds. 
5. **Email Delivery Delay (~1.0s - 5.0s)**: The time it takes for the recipient's mail server (or push notification service) to process the incoming email and push the notification to your device.

**Total Realistic Delay**: Expect around **3 to 10 seconds** from the exact moment a coin mathematically enters the top gainers list on the exchange to the moment your device receives the email notification.

## Screenshots

<table>
  <tr>
	 <td>
		<img src="terminal%20output%20screenshots/1.png" alt="Terminal output showing live top gainers" />
	 </td>
	 <td>
		<img src="terminal%20output%20screenshots/email%20ss.png" alt="Email alert showing an entered and dropped coin" />
	 </td>
  </tr>
</table>

## Project Files

- `main.py` - the bot itself.
- `.env.example` - template for local secrets and SMTP settings.
- `requirements.txt` - Python dependencies.

## Quick Start on Windows

1. Install Python 3.11 or newer from python.org.
2. Open PowerShell inside the project folder.
3. Create a virtual environment:

	```powershell
	py -3 -m venv .venv
	```

4. Activate it:

	```powershell
	.\.venv\Scripts\Activate.ps1
	```

5. Install dependencies:

	```powershell
	pip install -r requirements.txt
	```

6. Create your local config file:

	```powershell
	Copy-Item .env.example .env
	```

7. Edit `.env` with your SMTP details and recipient email address.
8. Run the bot:

	```powershell
	python main.py
	```

If PowerShell blocks script activation, run this once in an elevated PowerShell window:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## Configuration

Use `.env` for your private settings. Keep `.env.example` in GitHub and keep `.env` local only.

| Variable | Purpose | Example |
| --- | --- | --- |
| `TOP_X` | How many top gainers to track | `10` |
| `POLL_INTERVAL_SECONDS` | How often Binance is checked | `1` |
| `HEARTBEAT_INTERVAL_SECONDS` | How often the bot prints a full status snapshot | `30` |
| `SMTP_HOST` | Outgoing mail server | `smtp.gmail.com` |
| `SMTP_PORT` | SMTP port | `587` |
| `SMTP_USERNAME` | Email account that sends alerts | `your_email@gmail.com` |
| `SMTP_PASSWORD` | SMTP password or Gmail app password | `your_app_password` |
| `EMAIL_TO` | One or more alert recipients | `recipient@example.com` |

### Gmail Note

If you use Gmail, create an App Password instead of your normal account password. Google requires 2-Step Verification before App Passwords are available.

## Gmail App Password Setup

To get email alerts working, assuming you want to use a Gmail account to send the emails, you only need to change a few specific lines under the `# SMTP email alert settings` section.

Here is exactly what you need to change:

1. Update the `.env` file.

	Modify these 4 lines with your actual details:

	```env
	# Change this to the Gmail address that will SEND the emails
	SMTP_USERNAME=your.actual.email@gmail.com

	# DO NOT use your normal Gmail password! See step 2 below to get an "App Password"
	SMTP_PASSWORD=abcd1234abcd1234

	# Usually the exact same as SMTP_USERNAME
	EMAIL_FROM=your.actual.email@gmail.com

	# Change this to the email address where you want to RECEIVE the alerts (can be the same email)
	EMAIL_TO=where.to.receive@gmail.com
	```

2. The most important part: `SMTP_PASSWORD` (App Password).

	Because Google has increased security, you cannot use your normal Gmail login password here. The script will crash with an authentication error.

	Instead, you need to generate a special 16-character App Password. Here is exactly how to get it:

	1. Go to your Google Account Management page at myaccount.google.com.
	2. Go to the Security tab on the left.
	3. Scroll down to "How you sign in to Google" and ensure 2-Step Verification is turned ON.
	4. Once 2-Step Verification is on, type App Passwords into the search bar at the top of the Google Account page and click it. Alternatively, look at the bottom of the 2-Step Verification page.
	5. Give the app a name, for example "Binance Bot", and click Create.
	6. Google will give you a 16-letter password in a yellow box, for example `fxqa brml opsx vntp`.
	7. Copy that password and paste it into your `.env` file in the `SMTP_PASSWORD` field. Remove the spaces so it looks like `SMTP_PASSWORD=fxqabrmlopsxvntp`.

Final look at the configuration:

Your final email configuration in the `.env` file should look something like this:

```env
# SMTP email alert settings
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USE_TLS=true
SMTP_USE_SSL=false
SMTP_USERNAME=johndoe@gmail.com
SMTP_PASSWORD=xxyyzzxxyyzzxxyy
EMAIL_FROM=johndoe@gmail.com
EMAIL_TO=johndoe@gmail.com
EMAIL_SUBJECT_PREFIX=[Binance Top Gainers]
```

Save the file and run your script again. The bot will now be able to successfully send you emails.

## `.env.example`

The repository includes a clean `.env.example` file you can copy into `.env`. Replace every placeholder value with your own details.

## Linux VPS Deployment

### Option 1: `tmux`

1. SSH into your VPS.
2. Install Python 3 and create a virtual environment.
3. Start a `tmux` session:

	```bash
	tmux new -s binance-bot
	```

4. Activate the venv, install requirements, and run:

	```bash
	source .venv/bin/activate
	pip install -r requirements.txt
	python main.py
	```

5. Detach with `Ctrl-b` then `d`.

### Option 2: `systemd`

Create a service file like this:

```ini
[Unit]
Description=Binance Top Gainers Email Bot
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=/opt/binance-top-gainers-bot
ExecStart=/opt/binance-top-gainers-bot/.venv/bin/python /opt/binance-top-gainers-bot/main.py
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

Then enable it:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now binance-top-gainers-bot.service
sudo systemctl status binance-top-gainers-bot.service
```

## Troubleshooting

- If the bot prints no email alerts, confirm `SMTP_USERNAME`, `SMTP_PASSWORD`, and `EMAIL_TO` are set correctly.
- If Gmail rejects login, you probably need an App Password.
- If Binance throttles requests, the bot will back off automatically and retry.
- If you do not want a large tracked list, lower `TOP_X` to `10` or `20`.

## Notes

- No GUI is included by design.
- `.env` is intentionally not meant to be committed.
- The screenshots in this repository come from the live terminal and email alert flow.