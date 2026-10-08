import { afterAll, describe, expect, it } from 'vitest'

import { service } from './support'

/* 20261008170200_first_admin.sql. Uses the real address, so it removes any local account
 * for it first and last — the local stack must not keep a confirmed account for a real
 * person's email between runs. */
const FIRST_ADMIN = 'thaisa.uoft@gmail.com'

async function removeExisting() {
  const { data, error } = await service.auth.admin.listUsers({ perPage: 1000 })
  if (error) throw error
  for (const user of data.users.filter((u) => u.email === FIRST_ADMIN)) {
    await service.auth.admin.deleteUser(user.id)
  }
}

async function isAdmin(userId: string) {
  const { data } = await service.from('admins').select('auth_user_id').eq('auth_user_id', userId)
  return data!.length === 1
}

afterAll(removeExisting)

describe('first admin', () => {
  it('is not granted to an unconfirmed account, and is granted once the email is confirmed', async () => {
    await removeExisting()
    const { data, error } = await service.auth.admin.createUser({ email: FIRST_ADMIN, email_confirm: false })
    expect(error).toBeNull()
    const id = data.user!.id

    expect(await isAdmin(id)).toBe(false)

    await service.auth.admin.updateUserById(id, { email_confirm: true })
    expect(await isAdmin(id)).toBe(true)
  })

  it('is granted at once to an account created confirmed, as Google sign-in does', async () => {
    await removeExisting()
    const { data } = await service.auth.admin.createUser({ email: FIRST_ADMIN, email_confirm: true })
    expect(await isAdmin(data.user!.id)).toBe(true)
  })

  it('is not granted to any other address', async () => {
    const { data } = await service.auth.admin.createUser({
      email: `not-admin-${crypto.randomUUID()}@test.invalid`,
      email_confirm: true,
    })
    expect(await isAdmin(data.user!.id)).toBe(false)
  })
})
