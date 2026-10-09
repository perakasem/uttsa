import QRCode from 'qrcode'

/* The card's QR as an SVG path, so the component can draw it with token colours (the
 * `qrcode` package's own SVG and canvas output take literal colours).
 *
 * Error correction M: the code is read off a phone screen, often under glare, and the
 * payload is short enough that M stays at version 2 (25 modules, as in the design). */

/* Modules of quiet zone on each side. The spec minimum is 4. */
export const QUIET_ZONE = 4

export type QrSymbol = {
  /** Modules per side, quiet zone excluded. */
  size: number
  /** One `h`-run per row of dark modules, in module units, origin at the top-left module. */
  path: string
}

export function qrSymbol(text: string): QrSymbol {
  const { modules } = QRCode.create(text, { errorCorrectionLevel: 'M' })
  const size = modules.size
  let path = ''
  for (let y = 0; y < size; y++) {
    let x = 0
    while (x < size) {
      if (!modules.get(y, x)) {
        x++
        continue
      }
      const start = x
      while (x < size && modules.get(y, x)) x++
      path += `M${start} ${y}h${x - start}v1h${start - x}z`
    }
  }
  return { size, path }
}
