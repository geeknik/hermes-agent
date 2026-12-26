import './create-account-card.css'

import { useStore } from '@nanostores/react'

import { useFirstTimeCopy } from '@/app/discovery/first-time-copy'
import { Codicon } from '@/components/ui/codicon'
import { $signUpRequired, startSignUp } from '@/store/visitor-access'

/**
 * "Create an Account" at the foot of the chat sidebar (Figma 18695:18439), for as long as sign up is
 * required. Clicking anywhere on the card starts sign-up.
 */
export function CreateAccountCard() {
  const copy = useFirstTimeCopy().account
  const signUpRequired = useStore($signUpRequired)

  if (!signUpRequired) {
    return null
  }

  return (
    <button
      className="portal-account-offer"
      data-slot="create-account-offer"
      onClick={() => startSignUp('sidebar')}
      type="button"
    >
      <span className="portal-account-offer-words">
        <span className="portal-account-offer-title">{copy.title}</span>
        <span className="portal-account-offer-body">{copy.body}</span>
      </span>
      <Codicon aria-hidden className="portal-account-offer-chevron" name="chevron-right" />
    </button>
  )
}
