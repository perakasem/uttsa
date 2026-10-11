import { useCallback, useEffect, useState, type FormEvent, type KeyboardEvent } from 'react'

import { Alert } from '../../components/Status'
import { listPartners, savePartner, type AdminPartner } from '../../lib/api/partners'
import { offer, rewardTitle } from '../../lib/offer'
import { checkTiers, rowsFromTiers, type TierCheck, type TierRow } from '../../lib/rewardForm'
import admin from './AdminMembers.module.css'
import styles from './AdminPartners.module.css'
import { linkStatus } from './linkStatus'
import { PartnerLink } from './PartnerLink'

/* Partners and rewards (A2, A3). Built from AdminPartners.dc.html and AdminStaff.dc.html,
 * merged: each partner is a row that opens to its reward editor and its scanner link, so
 * setting up a partner and handing over its link happen in one place. The design's
 * permanent editor sidebar and the separate Scanner links page are gone (product
 * decision after gate 6).
 *
 * Saving goes through save_partner, which retires a changed reward rather than editing it,
 * so past redemptions keep the reward that was live when they happened. */

/* 'none' keeps the partner listed with no current reward: save_partner retires the live
 * one and adds nothing. */
type RewardType = 'flat_discount' | 'none'

type Draft = { id: string | null; name: string; category: string; type: RewardType; rows: TierRow[]; terms: string[] }

const EMPTY: Draft = { id: null, name: '', category: '', type: 'flat_discount', rows: rowsFromTiers([]), terms: [] }

function draftOf(p: AdminPartner): Draft {
  return {
    id: p.id,
    name: p.name,
    category: p.category ?? '',
    type: p.reward ? 'flat_discount' : 'none',
    rows: rowsFromTiers(p.reward?.tiers ?? []),
    terms: p.reward?.terms ?? [],
  }
}

export default function AdminPartners() {
  const [partners, setPartners] = useState<AdminPartner[] | null>(null)
  const [loadError, setLoadError] = useState(false)
  // One panel open at a time: a partner's id, or 'new' for the New partner card.
  const [openId, setOpenId] = useState<string | 'new' | null>(null)
  // Raw links generated on this page, by partner. Only their hash is stored, so this is
  // the only place a link can be copied from; kept here so collapsing a panel keeps it.
  const [fresh, setFresh] = useState<Record<string, string>>({})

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
  const toggle = (id: string) => setOpenId((open) => (open === id ? null : id))

  return (
    <>
      <header className={admin.header}>
        <div className={admin.titleBlock}>
          <h1 className={admin.title}>Partners and rewards</h1>
          {partners && (
            <span className={admin.summary}>
              {partners.length} {partners.length === 1 ? 'partner' : 'partners'} · {live}
              {live === 1 ? ' reward' : ' rewards'}
            </span>
          )}
        </div>
        <button type="button" className={admin.primary} onClick={() => setOpenId('new')} disabled={openId === 'new'}>
          New partner
        </button>
      </header>

      <section aria-label="Partners" className={styles.list}>
        {loadError && <Alert title="Couldn’t load partners">Reload the page to try again.</Alert>}

        {openId === 'new' && (
          <div className={styles.card}>
            <div className={styles.newHead}>
              <h2 className={styles.newTitle}>New partner</h2>
            </div>
            <div className={styles.panel}>
              <Editor
                draft={EMPTY}
                onCancel={() => setOpenId(null)}
                onSaved={(id) => {
                  load()
                  setOpenId(id)
                }}
              />
              <div className={styles.linkColumn}>
                <h3 className={styles.panelTitle}>Scanner link</h3>
                <p className={admin.hint}>Save the partner first, then generate its link here.</p>
              </div>
            </div>
          </div>
        )}

        {partners?.length === 0 && openId !== 'new' && (
          <p className={admin.summary}>No partners yet. Add the first with New partner.</p>
        )}

        {partners?.map((p) => {
          const { headline } = offer(p.reward?.tiers ?? [])
          const detail = [p.category, p.reward?.terms.join(', ')].filter(Boolean).join(' · ')
          const status = linkStatus(p)
          const isOpen = openId === p.id
          const panelId = `partner-panel-${p.id}`
          return (
            <div key={p.id} className={styles.card}>
              <button
                type="button"
                className={styles.row}
                aria-expanded={isOpen}
                aria-controls={panelId}
                onClick={() => toggle(p.id)}
              >
                <span className={styles.who}>
                  <span className={styles.name}>{p.name}</span>
                  {detail && <span className={styles.detail}>{detail}</span>}
                </span>
                <span className={styles.offer}>
                  <span className={styles.pct}>{headline ? `${headline} off` : 'No reward'}</span>
                  <span className={`${styles.staff} ${styles[status.tone]}`}>{status.sentence}</span>
                </span>
                {/* Pencil to open, X to close. The row's aria-expanded already says which. */}
                <span className={styles.toggle} aria-hidden="true">
                  <svg className={styles.toggleIcon} viewBox="0 0 18 18">
                    {isOpen ? <path d="M4.5 4.5l9 9M13.5 4.5l-9 9" /> : <path d="M3 15l.75-3.25L11.5 4a1.6 1.6 0 012.5 2.5l-7.75 7.75z" />}
                  </svg>
                </span>
              </button>

              {isOpen && (
                <div id={panelId} className={styles.panel}>
                  <Editor draft={draftOf(p)} onCancel={() => setOpenId(null)} onSaved={load} />
                  <PartnerLink
                    partner={p}
                    token={fresh[p.id] ?? null}
                    onGenerated={(token) => {
                      setFresh((f) => ({ ...f, [p.id]: token }))
                      load()
                    }}
                    onRevoked={() => {
                      setFresh(({ [p.id]: _, ...rest }) => rest)
                      load()
                    }}
                  />
                </div>
              )}
            </div>
          )
        })}
      </section>
    </>
  )
}

function Editor({ draft: initial, onCancel, onSaved }: { draft: Draft; onCancel: () => void; onSaved: (id: string) => void }) {
  const [draft, setDraft] = useState(initial)
  const [newTerm, setNewTerm] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [result, setResult] = useState<{ ok: true } | { ok: false; title: string; detail: string } | null>(null)

  const none = draft.type === 'none'
  const check: TierCheck = none ? { ok: true, tiers: [] } : checkTiers(draft.rows)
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
        terms: none ? [] : draft.terms,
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
    <div className={styles.editorColumn}>
      <h3 className={styles.panelTitle}>Partner and reward</h3>

      <form className={admin.addForm} onSubmit={submit}>
        {/* Not designed: the name field. A new partner needs one typed, and a rename
         * should not need a new partner. */}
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
          <select
            id="ep-type"
            className={styles.select}
            value={draft.type}
            onChange={(e) => update({ type: e.target.value as RewardType })}
          >
            <option value="flat_discount">Flat discount</option>
            <option value="none">None</option>
            <option disabled>One-time reward (later)</option>
            <option disabled>Limited use (later)</option>
          </select>
        </div>

        {none && (
          <span className={admin.hint}>
            Stays on this list. Members won’t see it in Rewards until it has a reward again.
          </span>
        )}

        {/* Not designed: tiers. The design's single Discount field, one row per spend
         * threshold. One row from $0 is a flat discount. */}
        {!none && (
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
        )}

        <div className={admin.field}>
          <label htmlFor="ep-cat">Category</label>
          <input id="ep-cat" maxLength={60} value={draft.category} onChange={(e) => update({ category: e.target.value })} />
        </div>

        {!none && (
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
        )}

        {!none && (
          <div className={styles.previewBlock}>
            <span className={styles.eyebrow}>Member sees</span>
            <div className={styles.preview}>
              <div className={styles.who}>
                <span className={styles.previewName}>{draft.name.trim() || 'Untitled partner'}</span>
                {draft.category.trim() && <span className={styles.detail}>{draft.category.trim()}</span>}
              </div>
              <span className={styles.previewPct}>{preview.headline ?? '—'}</span>
            </div>
          </div>
        )}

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
    </div>
  )
}
