import { cva } from "class-variance-authority"

// people.css .source: a bare grey glyph, no box and no brand colour (the
// Powerset site is monochrome). "sm" is the table size, "md" the larger one for looser layouts. The
// LinkedIn and X glyphs are drawn two steps larger so their filled marks read as heavy as the
// outlines. A count (results.css .network-source) sits after the glyph in tabular figures.
export const sourcePillVariants = cva(
  "source inline-flex items-center justify-center gap-1 text-[10px] text-muted-foreground font-semibold tabular-nums",
  {
    variants: {
      size: {
        sm: "h-5 [&_svg]:size-[11px] [&[data-c=linkedin]_svg]:size-[13px] [&[data-c=x]_svg]:size-[13px]",
        md: "h-6 [&_svg]:size-3.5 [&[data-c=linkedin]_svg]:size-4 [&[data-c=x]_svg]:size-4",
      },
    },
    defaultVariants: {
      size: "sm",
    },
  },
)
