import type { SVGProps } from "react"

import { cn } from "@/lib/utils"

// Powerset's PS mark, from the header of preview.powerset.dev (viewBox 0 0 240 96).
const PS_POLYGONS = [
  "0,0 98,0 116,18 116,30 0,30",
  "0,36 116,36 116,48 98,66 0,66",
  "0,72 36,72 36,96 0,96",
  "142,0 240,0 240,30 124,30 124,18",
  "124,36 222,36 240,54 240,66 142,66 124,48",
  "124,72 240,72 240,78 222,96 124,96",
]

/** The Powerset mark: the PS in ink on a black square. Decorative; its host carries the words. */
export function PowersetMark({ className, ...rest }: SVGProps<SVGSVGElement>) {
  return (
    <svg viewBox="0 0 400 400" aria-hidden className={cn("size-6 shrink-0", className)} {...rest}>
      <rect width="400" height="400" fill="#000000" />
      <g transform="translate(60 144) scale(1.1667)" fill="#e9e9e5">
        {PS_POLYGONS.map((points) => (
          <polygon key={points} points={points} />
        ))}
      </g>
    </svg>
  )
}
