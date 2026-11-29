# Vendored libraries

| file         | what                                  | version | licence                      |
|--------------|---------------------------------------|---------|------------------------------|
| `qrcode.mjs` | qrcode-generator, `dist/qrcode.mjs`   | 2.0.4   | MIT, `qrcode.LICENSE`        |
| `jsQR.js`    | jsQR, `dist/jsQR.js` (QR decoder)     | 1.4.0   | Apache 2.0, `jsQR.LICENSE`   |

Both are copied from their npm packages unchanged. `jsQR.js` is loaded only in browsers that
have no `BarcodeDetector`.
