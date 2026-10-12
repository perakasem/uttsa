import { useId, useState } from 'react'

import { BrandMark } from '../components/BrandMark'
import { SparkleBursts } from '../components/SparkleBursts'
import { Unavailable, Waiting } from '../components/Status'
import { listRewards, type PartnerReward } from '../lib/api/rewards'
import { REWARDS_KEY, useCached } from '../lib/cache'
import { offer } from '../lib/offer'
import { matchesPartner } from '../lib/search'
import styles from './Rewards.module.css'

/* `/rewards` — partners, offers, terms (M3; design: Rewards). */
export default function Rewards() {
  const rewards = useCached(REWARDS_KEY, listRewards)
  const [query, setQuery] = useState('')

  if (rewards === 'loading') return <Waiting />
  if (rewards === 'error') return <Unavailable />

  const count = rewards.length
  const shown = rewards.filter((reward) => matchesPartner(reward, query))
  return (
    <main className={styles.screen}>
      <header className={styles.header}>
        <h1>Available Rewards</h1>
        {/* Not designed: the empty list. Same line, saying so. */}
        <p className={styles.lede}>{lede(count, rewards.some(hasDetails))}</p>
        {/* Not designed: search. Filters the loaded list as you type. */}
        {count > 0 && (
          <input
            type="search"
            className={styles.search}
            placeholder="Search partners"
            aria-label="Search partners"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            enterKeyHint="search"
            autoComplete="off"
          />
        )}
      </header>

      <ul className={styles.list}>
        {shown.map((reward) => (
          <RewardItem key={reward.partnerId} reward={reward} />
        ))}
      </ul>
      {count > 0 && shown.length === 0 && <p className={styles.noMatch}>No partners match “{query.trim()}”.</p>}

      {/* Not designed: the end of the list. Quiet space with the logo centred in it; a tap sparkles. */}
      <SparkleBursts className={styles.end}>
        <BrandMark size="xxl" />
      </SparkleBursts>
    </main>
  )
}

/* "7 rewards available. Tap reward to view details." */
function lede(count: number, anyDetails: boolean): string {
  if (count === 0) return 'No rewards yet.'
  if (count === 1) return anyDetails ? '1 reward available. Tap it to view details.' : '1 reward available.'
  return anyDetails ? `${count} rewards available. Tap reward to view details.` : `${count} rewards available.`
}

/* A reward opens when it has something the closed card does not show: tiers or terms. */
function hasDetails(reward: PartnerReward): boolean {
  return offer(reward.tiers).tiers.length > 0 || reward.terms.length > 0
}

/* Exported for the admin's "Member sees" preview, so it is this item, not a copy of it. */
export function RewardItem({ reward }: { reward: PartnerReward }) {
  const { headline, tiers } = offer(reward.tiers)
  const hasTerms = reward.terms.length > 0
  const opens = hasDetails(reward)
  const [termsOpen, setTermsOpen] = useState(false)
  const termsId = useId()
  return (
    // The whole card opens its details, as the header promises. The chevron is the keyboard
    // and screen-reader control; its click bubbles here rather than toggling twice.
    <li
      className={`${styles.item} ${opens ? styles.withTerms : ''}`}
      onClick={opens ? () => setTermsOpen((open) => !open) : undefined}
    >
      <div className={styles.who}>
        <span className={styles.name}>{reward.name}</span>
      </div>
      {headline ? (
        <div className={styles.discount}>
          <span className={styles.percent}>{headline}</span>
          <span className={styles.off}>off</span>
        </div>
      ) : (
        <span className={styles.title}>{reward.title}</span>
      )}

      {/* Not designed: the details. Collapsed to a chevron on a warm disc right of the
       * discount; open, they sit under a rule across the card, in the left column: the
       * tiered discount, then the terms. */}
      {opens && (
        <>
          {/* Opens and closes smoothly (.termsReveal); closed, the details are hidden from
           * screen readers and taps once the close has run. */}
          <div className={styles.termsReveal} data-open={termsOpen || undefined}>
            <div id={termsId} className={styles.termsRow}>
              {/* The category, opposite the first label: shown only with the detail, not in the list. */}
              {reward.category && <span className={styles.category}>{reward.category}</span>}
              {tiers.length > 0 && (
                <>
                  <span id={`${termsId}-tiers`} className={styles.termsLabel}>
                    Discount
                  </span>
                  <ul className={`${styles.terms} ${styles.tierList}`} aria-labelledby={`${termsId}-tiers`}>
                    {tiers.map((tier) => (
                      <li key={tier} className={styles.term}>
                        {tier}
                      </li>
                    ))}
                  </ul>
                </>
              )}
              {hasTerms && (
                <>
                  <span id={`${termsId}-label`} className={styles.termsLabel}>
                    Terms
                  </span>
                  <ul className={styles.terms} aria-labelledby={`${termsId}-label`}>
                    {reward.terms.map((term) => (
                      <li key={term} className={styles.term}>
                        {term}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          </div>
          <button
            type="button"
            className={styles.termsToggle}
            aria-label="Details"
            aria-expanded={termsOpen}
            aria-controls={termsId}
          >
            <svg className={`${styles.chevron} ${termsOpen ? styles.chevronOpen : ''}`} viewBox="0 0 12 12" aria-hidden="true">
              <path d="M2.5 4.5L6 8l3.5-3.5" />
            </svg>
          </button>
        </>
      )}
    </li>
  )
}
