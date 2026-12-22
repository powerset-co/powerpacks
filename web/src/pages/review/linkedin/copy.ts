// The LinkedIn stage's own words: the card and its options, the guidance box, and the finished
// panel. Words other stages share live in lib/review/copy.ts.

/** "Is this the right profile? Or Skip?": the Skip in the middle is the link. */
export const QUESTION = { usual: "Is this the right profile?", or: " Or ", after: "?" } as const

export const DECISION = {
  no: "No",
  noneOfThese: "None of these",
  use: "Use this profile",
  skip: "Skip",
} as const

/** Over the card: the people still to check, this one included. */
export function leftToCheck(count: number): string {
  return `${count} left`
}

export const OPTIONS_INTRO = "We found more than one possible profile — pick the right one."

export const OPTION = {
  unfetched: "LinkedIn — profile not fetched yet",
  researchSummary: "Research summary",
} as const

export const GUIDANCE = {
  summary: "Wrong person? Provide LinkedIn or re-research",
  placeholder: "Paste a LinkedIn URL to apply it directly, or describe the right person to re-research",
  submit: "Retarget",
} as const

export const FINISHED = {
  title: "Review Complete",
  note: "Updating your index.",
  hint: "You can search your confirmed contacts while you wait.",
} as const
