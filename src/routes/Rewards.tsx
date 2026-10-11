import { useId, useState } from 'react'

import { BrandMark } from '../components/BrandMark'
import { MemberNav } from '../components/MemberNav'
import { Unavailable, Waiting } from '../components/Status'
import { listRewards, type PartnerReward } from '../lib/api/rewards'
import { REWARDS_KEY, useCached } from '../lib/cache'
import { offer } from '../lib/offer'
import styles from './Rewards.module.css'

/* `/rewards` — partners, offers, terms (M3; design: Rewards). */
export default function Rewards() {
  const rewards = useCached(REWARDS_KEY, listRewards)
  const [query, setQuery] = useState('')

  if (rewards === 'loading') return <Waiting />
  if (rewards === 'error') return <Unavailable />

  const count = rewards.length
  const shown = rewards.filter((reward) => matches(reward, query))
  return (
    <main className={styles.screen}>
      <header className={styles.header}>
        <h1>UTTSA Partner Rewards</h1>
        {/* Not designed: the empty list. Same line, saying so. */}
        <p className={styles.lede}>{lede(count, rewards.some((reward) => reward.terms.length > 0))}</p>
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

      {/* Not designed: the end of the list. Quiet space with the logo centred in it. */}
      <footer className={styles.end}>
        <BrandMark size="xxl" />
      </footer>

      <MemberNav />
    </main>
  )
}

/* "7 rewards available, each subject to terms. Tap one to view them." */
function lede(count: number, anyTerms: boolean): string {
  if (count === 0) return 'No rewards yet.'
  if (count === 1) return anyTerms ? '1 reward available, subject to terms. Tap it to view them.' : '1 reward available.'
  return anyTerms ? `${count} rewards available, each subject to terms. Tap one to view them.` : `${count} rewards available.`
}

/* Case- and accent-insensitive, every word must appear somewhere in the partner's name,
 * category, reward title or terms: "noodle 10" finds a noodle bar's 10% offer. */
function matches(reward: PartnerReward, query: string): boolean {
  const words = fold(query).split(/\s+/).filter(Boolean)
  if (words.length === 0) return true
  const text = fold([reward.name, reward.category, reward.title, ...reward.terms].join(' '))
  return words.every((word) => text.includes(word))
}

function fold(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
}

function RewardItem({ reward }: { reward: PartnerReward }) {
  const { headline, tiers } = offer(reward.tiers)
  const hasTerms = reward.terms.length > 0
  const [termsOpen, setTermsOpen] = useState(false)
  const termsId = useId()
  return (
    // The whole card opens its terms, as the header promises. The chevron is the keyboard
    // and screen-reader control; its click bubbles here rather than toggling twice.
    <li
      className={`${styles.item} ${hasTerms ? styles.withTerms : ''}`}
      onClick={hasTerms ? () => setTermsOpen((open) => !open) : undefined}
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

      {/* Not designed: tiered discounts. A muted line under the name, in the left column. */}
      {tiers.length > 0 && <p className={styles.tiers}>{tiers.join(' · ')}</p>}

      {/* Not designed: terms. Collapsed to a chevron in the card's bottom-right corner; open,
       * they sit under a rule across the card, in the left column. */}
      {hasTerms && (
        <>
          <div id={termsId} className={styles.termsRow} hidden={!termsOpen}>
            <span id={`${termsId}-label`} className={styles.termsLabel}>
              Terms
            </span>
            {/* The category, opposite "Terms": shown only with the detail, not in the list. */}
            {reward.category && <span className={styles.category}>{reward.category}</span>}
            <ul className={styles.terms} aria-labelledby={`${termsId}-label`}>
              {reward.terms.map((term) => (
                <li key={term} className={styles.term}>
                  {term}
                </li>
              ))}
            </ul>
          </div>
          <button
            type="button"
            className={styles.termsToggle}
            aria-label="Terms"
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
