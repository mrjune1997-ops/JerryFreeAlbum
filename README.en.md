# Jerry Free Album

<p>
  <a href="https://github.com/mrjune1997-ops/JerryFreeAlbum/releases/latest"><img src="https://img.shields.io/github/v/release/mrjune1997-ops/JerryFreeAlbum?display_name=tag&color=blue" alt="release"></a>
  <img src="https://img.shields.io/static/v1?label=license&message=Noncommercial&color=orange" alt="license">
  <img src="https://img.shields.io/static/v1?label=platform&message=Windows%20%2B%20Android&color=lightgrey" alt="platform">
  <img src="https://img.shields.io/static/v1?label=python&message=3.11%2B&color=3776ab" alt="python">
</p>

> A local-first **product catalog + quotation + proforma-invoice** tool.
> Windows desktop app (Python + WebView2) and an Android app (Kotlin + Compose) that pair over your
> own Wi-Fi, so the full catalog travels to the customer meeting in a phone.

[简体中文](README.md) | **English**

<p>
  <img src="screenshots/desktop-02-products.png" width="100%" alt="Product workspace">
</p>

Android app, using its built-in sample catalog:

<p>
  <img src="screenshots/android-01-empty.png" width="24%" alt="Album list">
  <img src="screenshots/android-02-sample-grid.png" width="24%" alt="Product grid">
  <img src="screenshots/android-03-sample-detail.png" width="24%" alt="Product detail">
</p>

> Phone screenshots come from the app's bundled **sample catalog** (generic placeholder data);
> no computer is required for them.

---

## What problem it solves

A typical export sales desk runs on four disconnected things: a 60 MB PDF catalog, an Excel price
list, product photos scattered across chat apps, and a PI that gets rebuilt by hand every time a
price changes.

Jerry Free Album merges them into one local dataset:

- **One product record** (photos, model numbers, specs, prices) feeds the catalog view, the
  quotation, the PI, and the phone app;
- **Change a price once** — currency conversion, tiered pricing and "price changed" flags on
  existing documents are handled by a single pricing engine;
- **The phone carries the whole catalog** — browse photos, check specs and quote on site, no
  internet and no laptop;
- **Your data stays on your machine** (SQLite + an image folder). No account, no cloud, no
  subscription.

## Features

### Catalog and products

- Multiple catalogs side by side, each with its own currency, price-visibility switch, cover and
  brand logo;
- Any number of photos per product (1:1 tiles, first photo becomes the cover), multiple model
  variants (SKUs), a spec table, and reusable model tags;
- Bulk import: drop a whole folder, models are matched from filenames;
- Read-only **Browse** mode: search by name / model / spec, click a photo for full screen — built for
  flipping through with a customer;
- Side-by-side comparison: one column per product, one row per spec, highest value highlighted, and
  you choose which specs take part.

### Pricing

- CNY is the **anchor value**; switching to USD/EUR converts at your saved rate and switching back
  restores the exact original — no rounding drift from repeated conversion;
- Tiered prices (quantity brackets), order-level discount, per-unit rebate, freight, tax, deposit
  percentage;
- Products without a price show "on request" instead of a fake `0`;
- After a rate update, existing documents keep their original-currency amounts until you explicitly
  re-sync prices.

### Quotations and PI

- Selection sheet: pick products on the left (across catalogs), edit quantities on the right, with
  live subtotals and totals;
- Several products can be **bound** into one group so the PI / PDF / HTML / long image keeps them
  shown together;
- PI document: number, date, seller profile, customer details, free-form clauses, electronic stamp,
  export language;
- Export: print / PDF, standalone HTML with inlined images (safe to send to a customer), Excel,
  long image, or copy as table;
- Customer records: number of past PIs, last order date, totals per currency, and "copy as new
  order" from a historical document.

### Phone sync (LAN only)

- The desktop generates a QR code; the phone scans it (or reads it from a screenshot) and pairs once;
- The phone downloads a whole catalog — cover, both logos, models, specs, price baseline — and works
  offline afterwards, including offline quotations;
- Price edits and new PIs on the phone can be pushed back to the desktop, with a guard for
  not-yet-uploaded changes;
- Capability negotiation: when the desktop is too old for a feature, the phone says so instead of
  silently dropping fields.

### Engineering notes

- The desktop is a single process: uvicorn on a local port inside a native WebView2 window. Closing
  the window stops the server — nothing is left running in the background;
- Port collisions shift automatically, a single-instance mutex prevents two copies fighting over the
  image folder, and crashes are logged with the log path shown in a dialog;
- Six UI languages: 简体中文 / English / Русский / Español / Português / العربية (RTL included);
- Export language is independent from the UI language, so a PI can go out in the customer's language.

## Screenshots

| Catalog library (empty) | Product workspace |
|---|---|
| ![](screenshots/desktop-01-library.png) | ![](screenshots/desktop-02-products.png) |

| Bulk import wizard | Pack & share with pre-flight checks |
|---|---|
| ![](screenshots/desktop-03-bulk-import.png) | ![](screenshots/desktop-04-pack.png) |

| Phone sync over LAN | Customers and PI history |
|---|---|
| ![](screenshots/desktop-05-phone-sync.png) | ![](screenshots/desktop-06-customers.png) |

Settings: image compression, capture recognition, appearance, local data

<img src="screenshots/desktop-07-settings.png" width="100%" alt="Settings">

> Every screenshot shows an **empty library** or the app's **built-in sample catalog**. No real
> customer, product, logo or price appears. The app itself ships without data: the first launch is an
> empty library.

## Repository layout

```
JerryFreeAlbum/
├── windows/                 Desktop app (Windows 10/11)
│   ├── desktop/             app_main.py entry, PyInstaller spec, installer scripts
│   ├── server/              FastAPI service: catalog, pricing, PI, sync, export (88 modules + tests)
│   ├── prototype/           Single-page front end (plain JS, no build step)
│   ├── i18n/                UI strings and language-pack compiler
│   ├── docs/                Design notes (price reports, archive format, iteration decisions)
│   └── tools/               Packaging checks and end-to-end scripts
└── android/                 Android app (minSdk 26 / target 35)
    ├── app/src/main/java/   Kotlin + Compose, 93 source files
    ├── app/src/test/        Unit tests and parsing fixtures
    └── tools/               Emulator and protocol verification scripts
```

The two apps version independently (desktop `1.4.7` / Android `1.11.1`), but **the API contract must
stay aligned**: any change to routes or response fields in `windows/server/mobile_api.py` requires
rebuilding the desktop app, otherwise the phone will mismatch silently.

## Quick start

### Desktop (development)

```bash
cd windows
python -m venv .venv
.venv\Scripts\activate
pip install -r server/requirements.txt

python desktop\app_main.py            # native window (recommended)
# or run the backend only and open http://127.0.0.1:8799/app in a browser
python -m uvicorn server.fx_api:app --port 8799
```

Requires Python 3.11+ (3.13 is what ships) and the WebView2 runtime, which Windows 10/11 already has.

The data directory defaults to `windows\server\data` in development; override it with an
environment variable:

```bash
set FREE_ALBUM_DATA=D:\my-album-data
python desktop\app_main.py
```

### Desktop (packaging)

```powershell
powershell -ExecutionPolicy Bypass -File windows\desktop\build.ps1 -Version 1.4.7
# output: windows\dist\JerryFreeAlbum\            portable folder
#         windows\dist\JerryFreeAlbum-1.4.7-portable.zip
#         windows\dist\JerryFreeAlbum-1.4.7-setup.exe   (needs Inno Setup 6)
```

The official `JerryFreeAlbum.exe` is a PyInstaller *onedir* build — extract the whole folder and run
the exe from there; copying the exe alone will not work.

### Android

```bash
cd android
# create local.properties with: sdk.dir=<path to your Android SDK>
gradlew.bat testDebugUnitTest      # unit tests
gradlew.bat assembleDebug          # output: app/build/outputs/apk/debug/
```

Requires JDK 17 and Android SDK 35. The APK attached to releases is **debug-signed**; provide
`keystore.properties` and build the release variant for real distribution.

## Data and backup

Everything lives in one directory, so copying that directory is a complete backup:

```
data/
├── album.db      catalogs, products, prices, customers, PIs (SQLite)
├── images/       product photos, one folder per catalog
├── packs/        generated share packages (zip)
├── selections/   exported standalone quotation HTML
└── logs/         runtime logs (start with desktop.log when something breaks)
```

The installed desktop build defaults to `%LOCALAPPDATA%\JerryFreeAlbum\data`; the portable build uses
`data` next to the exe. To relocate it, put one absolute path in `free_album_data.txt` beside the
program — no need to move the images.

## Security boundary of phone sync

- The sync port only exposes **read** endpoints (browse catalogs, read specs, look up prices, fetch
  images). Price edits, deletions and packing are not routed there; LAN requests to them return 404;
- Pairing-code generation, device listing and device revocation only work **locally**; LAN origins get
  403;
- Pairing codes expire after 10 minutes and any device can be revoked from the paired-device list;
- Turning sync off really stops the listener — it is not "closed in the UI but still listening";
- Sync stays inside your LAN and never touches a third-party server. Camera-based scanning has only
  been verified on an emulator, so validate it on your own phone.

## Tests

```bash
# Desktop (912 tests)
cd windows && python -m pytest server -q

# Android (125 tests)
cd android && gradlew.bat testDebugUnitTest
```

## Author

**Pan Junjie (Jerry Paul)**

- QQ: `1172972274`
- Email: `jerrypaul1997@qq.com`
- GitHub: [@mrjune1997-ops](https://github.com/mrjune1997-ops)

The in-app **Settings → About** panel shows the same details. Customer-facing quotations and PIs do
**not** carry the author's contact information; the credit only appears in the About panel and in
catalog-package metadata.

## License

**Noncommercial use only.** This repository uses [PolyForm Noncommercial 1.0.0](LICENSE) with two
additional terms: you may not add your own logo or re-brand it as your own product, and you may not
reverse engineer it to build a competing product.

- Free for personal study, research, hobby projects, schools and nonprofit organizations;
- **Any commercial use — including internal use by a company — requires a paid one-time buyout
  license.** See [COMMERCIAL-USE.md](COMMERCIAL-USE.md);
- Third-party dependencies keep their own licenses; see [THIRD-PARTY.md](THIRD-PARTY.md).

> License change: `v1.4.7` and earlier were released under MIT. Copies already obtained under MIT
> remain MIT; the current version of this repository is under the noncommercial license above.
