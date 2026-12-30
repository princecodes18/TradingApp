# OPPO A57 deployment and operations

[Return to the project](../README.md) · [Architecture](ARCHITECTURE.md)

## Choose a mode

| Use | Command | Data |
| --- | --- | --- |
| Explore on a computer | `python demo.py` | Temporary synthetic index candles. No broker connections. |
| Assemble the phone installer | `python tools/build_phone.py` | Reproducible source archive and two Termux scripts. |
| Run an installed phone server | `bash ~/a57 start` inside Termux | Private persistent state in the phone's Ubuntu environment. |

The repository is a source distribution. A computer running the demo never needs to connect to the existing OPPO. The release does not include the owner's password, pairing key or remote address.

## New phone installation

This build targets a clean ARM Android Termux environment. It uses PRoot with Ubuntu 24.04 under the Termux home directory. The setup script recognises ARM64 and 32-bit ARM, checks for about 4 GiB of free internal storage on first installation and requires internet access. The original bootstrap pins Ubuntu Base filenames and SHA-256 digests. Availability of that image, Ubuntu repositories and matching scientific Python wheels can change.

**Existing installation?** Leave it in place. This is a fresh installer, not a migration or an in-place upgrade. It checks a release digest and refuses to replace a different installed release. The repository has no copy of the existing phone's state. Avoid pausing a running server while depending on the loss monitor.

1. On a computer, open a terminal at the repository root. Keep hidden directories, including `.claude`. The two Python modules under that directory are runtime dependencies.
2. Run `python tools/build_phone.py`. The builder uses [an explicit file list](../deploy/phone-files.txt), normalises text line endings and embeds the archive checksum in the generated setup script. The template under `deploy/termux` is not the generated installer.
3. Transfer the complete `dist/A57App` folder to the phone's Download directory. It must contain `a57`, `app.tar.gz` and `setup.sh`. Do not include a laptop public key unless you have independently set up that pairing.
4. In Termux, grant storage access if required and run the generated setup.

```bash
termux-setup-storage
bash /sdcard/Download/A57App/setup.sh
```

5. Once setup succeeds, run the following commands in Termux. The test exercises an isolated app with network services turned off.

```bash
bash ~/a57 test
bash ~/a57 password
bash ~/a57 start
```

6. On the same phone open [the scanner](http://127.0.0.1:5050/scanner). The distribution username is `research`. Use the generated password printed in Termux. Check the data provider and the guard status before relying on any display.

The server listens on loopback. Keep it private. The app password is distinct from any Dhan sign-in or Upstox token. Never put a password, broker token or account export in a commit, screenshot, issue or CI setting.

## Data sources

**Charts and scanner.** The first launch defaults to saved candles. No licensed market-data files are bundled. For a connected scanner, open **Chart data** at `/chart/source` and select Upstox Analytics. The app attempts to validate the token against a NIFTY quote before replacing the current provider. Account access, entitlements and provider availability determine what can load. The other choices are saved data and the Dhan Data API for the chart. The live three-index scanner specifically needs Upstox.

**Dashboard.** The account view at `/` redirects to the Dhan sign-in page if no session exists. The Dhan feed badge reports that connection only. Check the chart's own provider, bar timestamp and quality label independently.

**Markets and Research.** These pages use NSE responses, published filings, industry descriptions, Wikipedia summaries and headline feeds. Delays, stale cached responses and missing fields are possible. A session can be closed while a last good market snapshot remains visible.

**Practice data.** The original nine numbered phone exercises use two local monthly CSVs containing particular historical bars. Those price files are intentionally excluded. A numbered case can show a missing-data message on a new phone. The original source expects `seed/IDX_I-13/2026-11.csv` and `seed/IDX_I-25/2026-10.csv` under the installed app for those legacy examples. The public build omits the entire seed directory. Open a recorded scanner case and choose **Review this setup** for a review based on your own archive. The desktop demo supplies three synthetic exercises instead.

## Account controls

The scanner cannot submit a trade. The dashboard contains a separate path for **real account actions** in [protection.py](../protection.py).

- The phone entry point blocks order entry through `/api/lab/live` and discipline enforcement through `/discipline/enforce`. Planning and discipline flags are advisory.
- Automatic protection starts off for a new installation. Arming it binds a daily loss limit to the current account and date. An armed setting can persist when restarting on the same day. Check the status after any restart.
- The code accepts a limit of ₹500 through ₹100,000 and watches weekdays from 09:00 through 15:50 IST. Its input is the positions response's realised plus unrealised P&L before estimated transaction charges. This differs from the journal's estimated net P&L.
- On a valid trigger or a confirmed manual stop, the controller can request an account-wide exit. It checks for flat positions, attempts to cancel remaining eligible orders and requests the trading lock. It checks positions, orders and switch status again. The automatic trigger latches to prevent repeated requests.
- A timeout, remaining exposure or unexpected response can interrupt the sequence. Check positions, orders and the switch directly in the broker platform. The app cannot guarantee protection during a network outage, expired session, Android suspension or a failed broker request.
- An unarmed or paused monitor, a displayed limit and a **Watching today** status have different meanings. Disabling the app monitor does not reverse a broker-side lock.

## Operations

| Termux command | Effect |
| --- | --- |
| `bash ~/a57 password` | Display the local app credentials privately. |
| `bash ~/a57 rotate` | Rotate the local server password. Restart for the change to take effect. |
| `bash ~/a57 test` | Check imports, access and scanner routes with temporary data. |
| `bash ~/a57 start` | Launch one Waitress process on 127.0.0.1:5050. The process lock prevents a duplicate. |
| `bash ~/a57 boot-on` or `boot-off` | Manage the optional Termux:Boot launcher. Android can still pause background work. |
| `bash ~/a57 wifi` | Optional restricted tunnel helper. Requires a separately paired laptop key. |
| `bash ~/a57 remote` | Optional private Tailscale Serve workflow. It requires separate installation and authorisation. |

The last two modes are optional parts of the original helper. No pairing key, remote host credentials or desktop connection wrapper is included. Keep the default local-only configuration for evaluation. Ctrl+C stops the foreground service in its own tab.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Scanner says **Paused** | Inspect the latest completed timestamp and retry message. The scanner rejects missing minutes and conflicting candle history. A single paused symbol does not diagnose a bad token. |
| Context has no direction | Inspect the weekly and daily evidence, prior sessions, event calendar and daily objective. Check for a saved Stand aside plan. |
| Quote visible but no new case | A cached quote, a forming candle and a confirmed five-minute setup are separate states. Check filters, session windows and the active provider. |
| No fresh alert after restart | Replay and recovered closes populate the archive silently. Keep the app tab visible for browser notices. |
| Empty chart on a clean installation | Choose an authorised market-data source or use the desktop demo. No real price history ships with this repository. |
| Installation reports a digest or version mismatch | Keep the existing installation intact. Confirm all three generated kit files came from the same build. |
