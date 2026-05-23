# Demo Flow

This flow is for showing Product Price Crawler to a non-technical customer in a
short call. Keep the demo small so network blocks, captchas, and slow websites do
not dominate the conversation.

## 1. Prepare

1. Build or run the app from source.
2. Keep the input small: 3 to 5 product codes.
3. Use product codes that are likely to have real product pages:
   - `246dw`
   - `243dw`
   - `7640dw`
   - `m211d`
   - `4003dw`
4. Close heavy apps if using a weak demo machine.
5. Keep technical logs closed unless the customer asks why one page failed.

## 2. Show open search

1. Paste 3 product codes into the keyword box.
2. Leave the website box empty.
3. Click `Chay`.
4. Explain that the app tries to find relevant product websites automatically,
   then stores partial results in SQLite during the run.
5. When rows appear, point out:
   - one row per keyword
   - one website/price pair per result slot
   - `(+N)` means that the same website has more matching products in details
   - contact/discontinued pages are not treated as normal prices

## 3. Show domain mode

1. Paste 2 or 3 keywords.
2. Paste known websites, one per line:
   - `hacom.vn`
   - `phongvu.vn`
   - `anphatpc.com.vn`
   - `dinhvangcomputer.vn`
   - `toannhan.com`
3. Click `Chay`.
4. Explain that domain mode keeps each entered website in a stable column, so
   multiple products from one website do not push later websites out of the
   table.

## 4. Show review actions

1. Double-click a price or website cell to open the detail popup.
2. Select a different product row if needed.
3. Use `Ctrl+click` on a source link to open the product page in the browser.
4. Use the search box above the table to filter by keyword, website, price, or
   URL.
5. Click a column header to sort.

## 5. Show export and reload

1. Click `Xuat Excel`.
2. Click `Mo Excel`.
3. Close and reopen the app.
4. Select the previous crawl run on the left side to show stored history.

## 6. Trial build talking points

- Trial builds are intentionally limited by keyword count per run.
- Exported files include a copyright/license notice sheet.
- A paid build can use a signed `license.json` file or a private build with
  stronger obfuscation.
- The source-visible license layer is a deterrent and delivery control, not an
  absolute desktop DRM system.

