import { useCallback, useEffect, useState, type FormEvent, type KeyboardEvent } from 'react'

import { Alert } from '../../components/Status'
import { listPartners, savePartner, type AdminPartner } from '../../lib/api/partners'
import { initials, offer, rewardTitle } from '../../lib/offer'
import { checkTiers, rowsFromTiers, type TierRow } from '../../lib/rewardForm'
import admin from './AdminMembers.module.css'
import styles from './AdminPartners.module.css'
import { linkStatus } from './linkStatus'

/* AdminPartners.dc.html (A2): partners, the reward each offers, and the editor. Saving
 * goes through save_partner, which retires a changed reward rather than editing it, so
 * past redemptions keep the reward that was live when they happened. */

type Draft = { id: string | null; name: string; category: string; rows: TierRow[]; terms: string[] }

const EMPTY: Draft = { id: null, name: '', category: '', rows: rowsFromTiers([]), terms: [] }

function draftOf(p: AdminPartner): Draft {
  return {
    id: p.id,
    name: p.name,
    category: p.category ?? '',
    rows: rowsFromTiers(p.reward?.tiers ?? []),
    terms: p.reward?.terms ?? [],
  }
}

export default function AdminPartners() {
  const [partners, setPartners] = useState<AdminPartner[] | null>(null)
  const [loadError, setLoadError] = useState(false)
  // `seq` remounts the editor for each Edit or New press; `selectedId` only highlights.
  const [editing, setEditing] = useState<{ seq: number; draft: Draft }>({ seq: 0, draft: EMPTY })
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const edit = (draft: Draft) => {
    setEditing((e) => ({ seq: e.seq + 1, draft }))
    setSelectedId(draft.id)
  }

  const load = useCallback(() => {
    listPartners()
      .then((rows) => {
        setPartners(rows)
        setLoadError(false)
      })
      .catch(() => setLoadError(true))
  }, [])

  useEffect(load, [load])

  const live = partners?.filter((p) => p.reward).length ?? 0

  return (
    <>
      <header className={admin.header}>
        <div className={admin.titleBlock}>
          <h1 className={admin.title}>Partners and rewards</h1>
          {partners && (
            <span className={admin.summary}>
              {partners.length} {partners.length === 1 ? 'partner' : 'partners'} · {live} live{' '}
              {live === 1 ? 'reward' : 'rewards'}
            </span>
          )}
        </div>
        <button type="button" className={admin.primary} onClick={() => edit(EMPTY)}>
          New partner
        </button>
      </header>

      <div className={admin.body}>
        <section aria-label="Partners" className={styles.list}>
          {loadError && <Alert title="Couldn’t load partners">Reload the page to try again.</Alert>}
          {partners?.length === 0 && <p className={admin.summary}>No partners yet. Add the first with New partner.</p>}
          {partners?.map((p, index) => {
            const { headline } = offer(p.reward?.tiers ?? [])
            const detail = [p.category, p.reward?.terms.join(', ')].filter(Boolean).join(' · ')
            return (
              <div key={p.id} className={`${styles.row} ${selectedId === p.id ? styles.selected : ''}`}>
                <div aria-hidden="true" className={`${styles.tile} ${index % 2 === 1 ? styles.tileRed : ''}`}>
                  {initials(p.name)}
                </div>
                <div className={styles.who}>
                  <span className={styles.name}>{p.name}</span>
                  {detail && <span className={styles.detail}>{detail}</span>}
                </div>
                <div className={styles.offer}>
                  <span className={styles.pct}>{headline ? `${headline} off` : 'No reward'}</span>
                  <span className={styles.staff}>{linkStatus(p).sentence}</span>
                </div>
                <button type="button" className={styles.edit} onClick={() => edit(draftOf(p))}>
                  Edit
                </button>
              </div>
            )
          })}
        </section>

        <Editor
          key={editing.seq}
          draft={editing.draft}
          onCancel={() => edit(EMPTY)}
          onSaved={(id) => {
            load()
            setSelectedId(id)
          }}
        />
      </div>
    </>
  )
}

function Editor({ draft: initial, onCancel, onSaved }: { draft: Draft; onCancel: () => void; onSaved: (id: string) => void }) {
  const [draft, setDraft] = useState(initial)
  const [newTerm, setNewTerm] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [result, setResult] = useState<{ ok: true } | { ok: false; title: string; detail: string } | null>(null)

  const check = checkTiers(draft.rows)
  const preview = offer(check.ok ? check.tiers : [])
  const update = (patch: Partial<Draft>) => {
    setDraft((d) => ({ ...d, ...patch }))
    setResult(null)
  }
  const setRow = (i: number, patch: Partial<TierRow>) =>
    update({ rows: draft.rows.map((r, j) => (j === i ? { ...r, ...patch } : r)) })

  function addTerm() {
    const term = newTerm?.trim()
    if (term && !draft.terms.includes(term)) update({ terms: [...draft.terms, term] })
    setNewTerm(null)
  }

  function onTermKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Enter') {
      event.preventDefault()
      addTerm()
    } else if (event.key === 'Escape') {
      setNewTerm(null)
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!check.ok) {
      setResult({ ok: false, title: 'Check the discount', detail: check.error })
      return
    }
    setSaving(true)
    try {
      const id = await savePartner({
        id: draft.id,
        name: draft.name,
        category: draft.category,
        title: rewardTitle(check.tiers),
        terms: draft.terms,
        tiers: check.tiers,
      })
      // A new partner is now an existing one: the next save edits it, not a second partner.
      setDraft((d) => ({ ...d, id }))
      setResult({ ok: true })
      onSaved(id)
    } catch {
      setResult({ ok: false, title: 'Couldn’t save', detail: 'Nothing was changed. Try again.' })
    } finally {
      setSaving(false)
    }
  }

  return (
    <aside aria-label={draft.id ? 'Edit reward' : 'New partner'} className={admin.add}>
      <div className={admin.addHeading}>
        <span className={styles.eyebrow}>{draft.id ? 'Editing' : 'New partner'}</span>
        <h2 className={styles.editingName}>{draft.name.trim() || 'Untitled partner'}</h2>
      </div>

      <form className={admin.addForm} onSubmit={submit}>
        {/* Not designed: the name field. The design shows the name only as the heading,
         * but a new partner needs one typed, and a rename should not need a new partner. */}
        <div className={admin.field}>
          <label htmlFor="ep-name">Partner name</label>
          <input
            id="ep-name"
            required
            maxLength={120}
            value={draft.name}
            onChange={(e) => update({ name: e.target.value })}
          />
        </div>

        <div className={admin.field}>
          <label htmlFor="ep-type">Reward type</label>
          <select id="ep-type" className={styles.select} defaultValue="flat_discount">
            <option value="flat_discount">Flat discount</option>
            <option disabled>One-time reward (later)</option>
            <option disabled>Limited use (later)</option>
          </select>
        </div>

        {/* Not designed: tiers. The design's single Discount field, one row per spend
         * threshold. One row from $0 is a flat discount. */}
        <fieldset className={styles.tiers}>
          <legend className={styles.legend}>Discount</legend>
          {draft.rows.map((row, i) => (
            <div key={i} className={styles.tierRow}>
              <div className={styles.affix}>
                <span className={styles.affixText}>From $</span>
                <input
                  aria-label={`Tier ${i + 1}: from spend, in dollars`}
                  inputMode="decimal"
                  value={row.minSpend}
                  onChange={(e) => setRow(i, { minSpend: e.target.value })}
                />
              </div>
              <div className={styles.affix}>
                <input
                  aria-label={`Tier ${i + 1}: discount percent`}
                  inputMode="numeric"
                  value={row.percent}
                  onChange={(e) => setRow(i, { percent: e.target.value })}
                />
                <span className={styles.affixText}>%</span>
              </div>
              {draft.rows.length > 1 && (
                <button
                  type="button"
                  className={styles.removeTier}
                  aria-label={`Remove tier ${i + 1}`}
                  onClick={() => update({ rows: draft.rows.filter((_, j) => j !== i) })}
                >
                  Remove
                </button>
              )}
            </div>
          ))}
          <button
            type="button"
            className={styles.dashed}
            onClick={() => update({ rows: [...draft.rows, { minSpend: '', percent: '' }] })}
          >
            Add tier
          </button>
          <span className={admin.hint}>
            {check.ok ? `Scanner shows: ${rewardTitle(check.tiers)}` : 'Add a tier for each spend threshold, e.g. 15% from $20.'}
          </span>
        </fieldset>

        <div className={admin.field}>
          <label htmlFor="ep-cat">Category</label>
          <input id="ep-cat" maxLength={60} value={draft.category} onChange={(e) => update({ category: e.target.value })} />
        </div>

        <div className={admin.field}>
          <span className={styles.legend}>Terms</span>
          <div className={styles.chips}>
            {draft.terms.map((term) => (
              <span key={term} className={styles.chip}>
                {term}
                <button
                  type="button"
                  className={styles.chipRemove}
                  aria-label={`Remove term: ${term}`}
                  onClick={() => update({ terms: draft.terms.filter((t) => t !== term) })}
                >
                  ×
                </button>
              </span>
            ))}
            {newTerm === null ? (
              <button type="button" className={styles.dashed} onClick={() => setNewTerm('')}>
                Add term
              </button>
            ) : (
              <input
                className={styles.termInput}
                aria-label="New term"
                autoFocus
                maxLength={40}
                value={newTerm}
                onChange={(e) => setNewTerm(e.target.value)}
                onKeyDown={onTermKey}
                onBlur={addTerm}
              />
            )}
          </div>
          <span className={admin.hint}>Short chips. Members read these at a glance.</span>
        </div>

        <div className={styles.previewBlock}>
          <span className={styles.eyebrow}>Member sees</span>
          <div className={styles.preview}>
            <div aria-hidden="true" className={`${styles.tile} ${styles.tileSmall}`}>
              {initials(draft.name || '?')}
            </div>
            <div className={styles.who}>
              <span className={styles.previewName}>{draft.name.trim() || 'Untitled partner'}</span>
              {draft.category.trim() && <span className={styles.detail}>{draft.category.trim()}</span>}
            </div>
            <span className={styles.previewPct}>{preview.headline ?? '—'}</span>
          </div>
        </div>

        <div className={styles.actions}>
          <button type="button" className={styles.secondary} onClick={onCancel}>
            Cancel
          </button>
          <button type="submit" className={admin.submit} disabled={saving}>
            {saving ? 'Saving…' : 'Save reward'}
          </button>
        </div>
      </form>

      {result?.ok && (
        <p role="status" className={admin.sent}>
          Saved.
        </p>
      )}
      {result && !result.ok && <Alert title={result.title}>{result.detail}</Alert>}

      <span className={admin.hint}>
        Changes apply from the next scan. Past redemptions keep the reward that was live when they happened.
      </span>
    </aside>
  )
}
