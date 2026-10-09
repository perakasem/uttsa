import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { MemberNav } from '../components/MemberNav'
import { Unavailable, Waiting } from '../components/Status'
import { listRewards, type PartnerReward } from '../lib/api/rewards'
import { initials, offer } from '../lib/offer'
import styles from './Rewards.module.css'

/* `/rewards` — partners, offers, terms (M3; design: Rewards). */
export default function Rewards() {
  const [rewards, setRewards] = useState<PartnerReward[] | 'loading' | 'error'>('loading')

  useEffect(() => {
    let cancelled = false
    listRewards()
      .then((list) => !cancelled && setRewards(list))
      .catch(() => !cancelled && setRewards('error'))
    return () => {
      cancelled = true
    }
  }, [])

  if (rewards === 'loading') return <Waiting />
  if (rewards === 'error') return <Unavailable />

  const count = rewards.length
  return (
    <main className={styles.screen}>
      <header className={styles.header}>
        <h1>Rewards</h1>
        {/* Not designed: the empty list. Same line, saying so. */}
        <p className={styles.lede}>
          {count === 0 ? 'No partners yet.' : `${count} ${count === 1 ? 'partner' : 'partners'}. Show your card at the till.`}
        </p>
      </header>

      <ul className={styles.list}>
        {rewards.map((reward, index) => (
          <RewardItem key={reward.partnerId} reward={reward} alternate={index % 2 === 1} />
        ))}
      </ul>

      <MemberNav />
    </main>
  )
}

function RewardItem({ reward, alternate }: { reward: PartnerReward; alternate: boolean }) {
  const { headline, tiers } = offer(reward.tiers)
  return (
    <li className={styles.item}>
      <div className={styles.top}>
        {/* The design alternates blue and red tiles down the list. */}
        <div aria-hidden="true" className={`${styles.tile} ${alternate ? styles.tileRed : ''}`}>
          {initials(reward.name)}
        </div>
        <div className={styles.who}>
          <span className={styles.name}>{reward.name}</span>
          {reward.category && <span className={styles.category}>{reward.category}</span>}
        </div>
        {headline ? (
          <div className={styles.discount}>
            <span className={styles.percent}>{headline}</span>
            <span className={styles.off}>off</span>
          </div>
        ) : (
          <span className={styles.title}>{reward.title}</span>
        )}
      </div>

      {/* Not designed: tiered discounts. One muted line under the header, lowest tier first. */}
      {tiers.length > 0 && <p className={styles.tiers}>{tiers.join(' · ')}</p>}

      <div className={styles.bottom}>
        <ul className={styles.terms} aria-label="Terms">
          {reward.terms.map((term) => (
            <li key={term} className={styles.chip}>
              {term}
            </li>
          ))}
        </ul>
        <Link to="/" className={styles.use} aria-label={`Show card for ${reward.name}`}>
          Use
          <svg className={styles.chevron} viewBox="0 0 12 12" aria-hidden="true">
            <path d="M4.5 2.5L8 6l-3.5 3.5" />
          </svg>
        </Link>
      </div>
    </li>
  )
}
