import { useId } from 'react'

import { INSTITUTIONS, LEVELS, type Details, type DetailsProblems, type Institution, type Level } from '../lib/institutions'
import { FieldNotice } from './FieldNotice'
import styles from '../routes/Setup.module.css'

/* Not designed: the membership details, asked at /join and confirmed at /setup (PRD M1,
 * M7). Level as three choices, institution as a list with "Other" opening a name field,
 * major as free text (PRD decision 11). Controlled: the page holds the values. Plain, in
 * the setup screen's field style, until there is a reference screen.
 *
 * `problems` puts a FieldNotice under each field named in it, and marks the field invalid;
 * the page passes them once someone has tried to submit. */
export function DetailsFields({
  value,
  onChange,
  problems = {},
}: {
  value: Details
  onChange: (next: Details) => void
  problems?: DetailsProblems
}) {
  const id = useId()
  const set = (patch: Partial<Details>) => onChange({ ...value, ...patch })
  // Wiring for a field that may have a notice: invalid, and described by it, while it does.
  const flag = (field: keyof DetailsProblems) =>
    problems[field]
      ? { 'aria-invalid': true, 'aria-describedby': `${id}-${field}-notice` }
      : { 'aria-invalid': false }
  // The status choices are three boxes, not one field, so their notice stands on its own.
  const notice = (field: keyof DetailsProblems) =>
    problems[field] && (
      <FieldNotice id={`${id}-${field}-notice`} attached={field !== 'level'}>
        {problems[field]}
      </FieldNotice>
    )

  return (
    <>
      <fieldset className={styles.field}>
        <legend className={styles.label}>Status</legend>
        <div className={styles.choices}>
          {LEVELS.map((level) => (
            <label key={level.value} className={styles.choice}>
              <input
                type="radio"
                {...flag('level')}
                name={`${id}-level`}
                value={level.value}
                required
                checked={value.level === level.value}
                onChange={() => set({ level: level.value as Level })}
                className={styles.choiceInput}
              />
              {level.label}
            </label>
          ))}
        </div>
        {notice('level')}
      </fieldset>

      <div className={styles.field}>
        <label htmlFor={`${id}-institution`} className={styles.label}>
          Institution
        </label>
        {/* The chevron is drawn by the wrapper: the native one is off so the field can match. */}
        <span className={styles.selectWrap}>
          <select
            id={`${id}-institution`}
            required
            value={value.institution ?? ''}
            onChange={(e) => set({ institution: (e.target.value || null) as Institution | null })}
            {...flag('institution')}
            className={`${styles.input} ${styles.select}`}
          >
            <option value="" disabled>
              Choose one
            </option>
            {INSTITUTIONS.map((institution) => (
              <option key={institution.value} value={institution.value}>
                {institution.label}
              </option>
            ))}
          </select>
        </span>
        {notice('institution')}
        {value.institution === 'other' && (
          <input
            aria-label="Institution name"
            type="text"
            required
            maxLength={200}
            placeholder="Institution name"
            value={value.institutionOther}
            onChange={(e) => set({ institutionOther: e.target.value })}
            {...flag('institutionOther')}
            className={styles.input}
          />
        )}
        {notice('institutionOther')}
      </div>

      <div className={styles.field}>
        <label htmlFor={`${id}-major`} className={styles.label}>
          Major or program
        </label>
        <input
          id={`${id}-major`}
          type="text"
          required
          maxLength={200}
          value={value.major}
          onChange={(e) => set({ major: e.target.value })}
          {...flag('major')}
          className={styles.input}
        />
        {notice('major')}
      </div>
    </>
  )
}
