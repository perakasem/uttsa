/* `/bill/:id` — the post-scan and post-self-report bill prompt, with skip, and undo for
 * self-reports. Gate 5 (M6, L4). */
import { useParams } from 'react-router-dom'

export default function Bill() {
  const { id } = useParams<{ id: string }>()
  return (
    <main>
      <h1>Bill</h1>
      <p className="placeholder">Gate 5 builds this screen. Redemption {id}.</p>
    </main>
  )
}
