/* A light haptic tick, best effort. Must be called inside a user gesture's handler (a
 * pointerup or click), or browsers ignore it.
 *
 * Android: the Vibration API. iOS has no Vibration API; Safari 18 and later tick when a
 * switch checkbox (<input type="checkbox" switch>) is toggled, including through a click on
 * its label, so one hidden pair is kept off-screen and its label clicked. Elsewhere,
 * nothing. */

let iosSwitch: HTMLLabelElement | null = null

function iosLabel(): HTMLLabelElement {
  if (iosSwitch) return iosSwitch
  const label = document.createElement('label')
  const input = document.createElement('input')
  input.type = 'checkbox'
  input.setAttribute('switch', '')
  input.tabIndex = -1
  label.append(input)
  label.setAttribute('aria-hidden', 'true')
  label.style.cssText = 'position:fixed;left:-100vw;top:0;opacity:0;pointer-events:none'
  document.body.append(label)
  iosSwitch = label
  return label
}

export function hapticTick(): void {
  if (typeof navigator === 'undefined') return
  if (typeof navigator.vibrate === 'function') {
    navigator.vibrate(8)
    return
  }
  iosLabel().click()
}
