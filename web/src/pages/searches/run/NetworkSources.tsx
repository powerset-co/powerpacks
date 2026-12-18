import { buildOperatorAttribution, OperatorBadges, WarmthCell } from "@/components/shared"
import { useOperatorAccounts } from "@/hooks/useOperatorAccounts"
import type { PersonAttribution } from "@/types/searches"

interface NetworkSourcesProps {
  attribution: PersonAttribution | null
  name: string
}

/**
 * Unified operator attribution for search results: warmest-first operator badges (each opens
 * that operator's channels, emails, and phone numbers on hover or click) paired with warmth.
 */
export function NetworkSources({ attribution, name }: NetworkSourcesProps) {
  const accountsDirectory = useOperatorAccounts()
  const { operators, topWarmth } = buildOperatorAttribution(attribution, null, accountsDirectory)
  if (!operators.length && topWarmth === null) return null
  return (
    <span className="result-network inline-flex items-center gap-2.5">
      {operators.length > 0 ? <OperatorBadges operators={operators} personName={name} /> : null}
      {topWarmth !== null ? (
        <WarmthCell warmth={topWarmth} operators={operators} personName={name} align="left" />
      ) : null}
    </span>
  )
}
