# Vendored libraries

| file         | what                                  | version | licence                      |
|--------------|---------------------------------------|---------|------------------------------|
| `qrcode.mjs` | qrcode-generator, `dist/qrcode.mjs`   | 2.0.4   | MIT, `qrcode.LICENSE`        |
| `jsQR.js`    | jsQR, `dist/jsQR.js` (QR decoder)     | 1.4.0   | Apache 2.0, `jsQR.LICENSE`   |
| `bip39-english.txt` | BIP 39 English wordlist, from `spec/vectors/` | sha256 `2f5eed53…dbda` | MIT (bitcoin/bips) |

The first two are copied from their npm packages unchanged. The wordlist is the spec's copy
(20 §4); `js/keys.js` checks its SHA-256 before using it. `jsQR.js` is loaded only in browsers that
have no `BarcodeDetector`.
