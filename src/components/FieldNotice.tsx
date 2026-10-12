import styles from './FieldNotice.module.css'

/* Not designed: a field's validation message, replacing the browser's bubble. A Toronto blue
 * tab tucked under its field: the field keeps its shape (outlined in navy while invalid,
 * Setup.module.css), and this rectangle, the field's width with the same rounded bottom,
 * slides out from behind it.
 *
 * Give the field `aria-invalid` and `aria-describedby={id}`, and render this right after
 * it, only while there is a message. Announced as it appears. `attached={false}` is for a
 * group with no single field to hang from (the status choices): a free-standing banner. */
export function FieldNotice({
  id,
  attached = true,
  children,
}: {
  id: string
  attached?: boolean
  children: string
}) {
  return (
    <p id={id} role="alert" className={`${styles.notice} ${attached ? styles.attached : ''}`}>
      {children}
    </p>
  )
}
