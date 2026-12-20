import { useState } from "react"

import { Badge } from "@/components/ui/badge"
import type { SetPersonEducation, SetPersonPosition } from "@/lib/api/setPeople"

import { CompanyLogo } from "./CompanyLogo"

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"] as const
const CLAMP_THRESHOLD = 180

const STAGE_LABELS: Record<string, string> = {
  PRE_SEED: "Pre-Seed",
  SEED: "Seed",
  SERIES_A: "Series A",
  SERIES_B: "Series B",
  SERIES_C: "Series C",
  SERIES_D: "Series D",
  SERIES_E: "Series E",
  SERIES_F: "Series F",
  SERIES_G: "Series G",
  SERIES_H: "Series H",
  SERIES_I: "Series I",
  LATE_STAGE: "Late Stage",
  IPO: "IPO",
  PUBLIC: "Public",
  EXITED: "Exited",
}

function formatStage(raw?: string | null): string {
  const text = (raw ?? "").trim()
  if (!text) return ""
  const upper = text.toUpperCase()
  if (upper === "VENTURE_UNKNOWN" || text === "0") return ""
  return STAGE_LABELS[upper] ?? text
}

function formatDate(raw?: string | null): string {
  const text = (raw ?? "").trim()
  if (!text) return ""
  const ym = /^(\d{4})-(\d{2})/.exec(text)
  if (ym?.[1] && ym[2]) {
    const month = Number(ym[2])
    if (month >= 1 && month <= 12) return `${MONTHS[month - 1]} ${ym[1]}`
    return ym[1]
  }
  const y = /^(\d{4})$/.exec(text)
  if (y?.[1]) return y[1]
  return text
}

function dateSpan(start?: string | null, end?: string | null, isCurrent?: boolean | null): string {
  const s = formatDate(start)
  const e = isCurrent ? "Present" : formatDate(end)
  if (s && e) return `${s} – ${e}`
  return s || e
}

function positionTitle(pos: SetPersonPosition): string {
  return (pos.position_title ?? pos.title ?? "").trim()
}

function positionCompany(pos: SetPersonPosition): string {
  return (pos.company_name ?? pos.company ?? "").trim()
}

function positionLogo(pos: SetPersonPosition): string {
  return (pos.company_logo_url ?? pos.logo_url ?? "").trim()
}

function positionCompanyUrl(pos: SetPersonPosition): string {
  const li = (pos.company_linkedin_url ?? "").trim()
  if (li) return li
  const domain = (pos.company_domain ?? "").trim()
  if (!domain) return ""
  return /^https?:\/\//i.test(domain) ? domain : `https://${domain}`
}

function companyNote(pos: SetPersonPosition): string {
  const facts: string[] = []
  if (pos.company_headcount && pos.company_headcount > 0) {
    facts.push(`${pos.company_headcount.toLocaleString()} people`)
  }
  const stage = formatStage(pos.company_stage)
  if (stage) facts.push(stage)
  if (pos.company_funding_total && pos.company_funding_total > 0) {
    facts.push(
      pos.company_funding_total >= 1e9
        ? `$${(pos.company_funding_total / 1e9).toFixed(1)}B raised`
        : pos.company_funding_total >= 1e6
          ? `$${(pos.company_funding_total / 1e6).toFixed(0)}M raised`
          : `$${Math.round(pos.company_funding_total / 1e3).toLocaleString()}K raised`,
    )
  }
  return facts.join(" · ")
}

function educationYears(edu: SetPersonEducation): string {
  const start = edu.start_year ? String(edu.start_year) : formatDate(edu.start_date)
  const end = edu.end_year ? String(edu.end_year) : formatDate(edu.end_date)
  if (start && end && start !== end) return `${start} – ${end}`
  return end || start
}

function DescriptionClamp({ text }: { text: string }) {
  const [expanded, setExpanded] = useState(false)
  const needsClamp = text.length > CLAMP_THRESHOLD || text.split("\n").length > 3
  return (
    <div className="mt-1">
      <p
        className={`m-0 whitespace-pre-line break-words text-xs leading-relaxed text-muted-foreground ${
          needsClamp && !expanded ? "line-clamp-3" : ""
        }`}
      >
        {text}
      </p>
      {needsClamp ? (
        <button
          type="button"
          className="mt-0.5 cursor-pointer border-0 bg-transparent p-0 text-[11px] font-medium text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
          onClick={() => setExpanded((prev) => !prev)}
        >
          {expanded ? "Show less" : "Show more"}
        </button>
      ) : null}
    </div>
  )
}

export interface HydratedProfileSectionsProps {
  positions?: readonly SetPersonPosition[] | null
  summary?: string | null
  education?: readonly SetPersonEducation[] | null
}

/** Consistent Work experience, About, and Education blocks shared across People and Companies drawers. */
export function HydratedProfileSections({ positions, summary, education }: HydratedProfileSectionsProps) {
  const roles = (positions ?? []).filter((pos) => positionTitle(pos) || positionCompany(pos))
  const schools = (education ?? []).filter((edu) => (edu.school_name ?? edu.school ?? "").trim())
  const about = (summary ?? "").trim()

  if (!roles.length && !about && !schools.length) return null

  return (
    <div className="flex min-w-0 flex-col gap-5" data-hydrated-profile>
      {roles.length > 0 ? (
        <section className="flex flex-col gap-2.5">
          <h3 className="m-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Work experience
          </h3>
          <ol className="m-0 flex list-none flex-col p-0" data-positions>
            {roles.map((pos, idx) => {
              const title = positionTitle(pos) || "Position"
              const company = positionCompany(pos)
              const logo = positionLogo(pos)
              const url = positionCompanyUrl(pos)
              const note = companyNote(pos)
              const span = dateSpan(pos.start_date, pos.end_date, pos.is_current)
              const description = (pos.description ?? "").trim()
              return (
                <li
                  key={`${title}-${company}-${pos.start_date ?? ""}-${idx}`}
                  className="grid grid-cols-[24px_minmax(0,1fr)] items-start gap-2.5 border-b border-line py-2.5 first:pt-0 last:border-b-0 last:pb-0"
                >
                  <CompanyLogo
                    company={company || title}
                    src={logo || undefined}
                    size={24}
                    className="mt-0.5"
                  />
                  <div className="flex min-w-0 flex-col gap-0.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="break-words text-[13px] font-semibold text-foreground">{title}</span>
                      <Badge variant={pos.is_current ? "ok" : "muted"}>
                        {pos.is_current ? "Current" : "Past"}
                      </Badge>
                    </div>
                    {company || note ? (
                      <div className="break-words text-xs text-muted-foreground">
                        {company ? (
                          url ? (
                            <a
                              href={url}
                              target="_blank"
                              rel="noreferrer"
                              className="text-foreground/90 no-underline hover:underline"
                            >
                              {company}
                            </a>
                          ) : (
                            <span className="text-foreground/90">{company}</span>
                          )
                        ) : null}
                        {note ? <span>{company ? ` · ${note}` : note}</span> : null}
                      </div>
                    ) : null}
                    {span ? (
                      <span className="text-[11px] tabular-nums text-muted-foreground/80">{span}</span>
                    ) : null}
                    {description ? <DescriptionClamp text={description} /> : null}
                  </div>
                </li>
              )
            })}
          </ol>
        </section>
      ) : null}

      {about ? (
        <section className="flex flex-col gap-1.5">
          <h3 className="m-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">About</h3>
          <p className="m-0 whitespace-pre-line break-words text-xs leading-relaxed text-muted-foreground">
            {about}
          </p>
        </section>
      ) : null}

      {schools.length > 0 ? (
        <section className="flex flex-col gap-2">
          <h3 className="m-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Education
          </h3>
          <ol className="m-0 flex list-none flex-col p-0" data-education>
            {schools.map((edu, idx) => {
              const school = (edu.school_name ?? edu.school ?? "").trim()
              const course = [edu.degree, edu.field_of_study].filter(Boolean).join(", ")
              const years = educationYears(edu)
              return (
                <li
                  key={`${school}-${idx}`}
                  className="flex flex-col gap-0.5 border-b border-line py-2 text-xs first:pt-0 last:border-b-0 last:pb-0"
                >
                  <span className="break-words font-semibold text-foreground">{school}</span>
                  {course ? <span className="break-words text-muted-foreground">{course}</span> : null}
                  {years ? (
                    <span className="text-[11px] tabular-nums text-muted-foreground/80">{years}</span>
                  ) : null}
                </li>
              )
            })}
          </ol>
        </section>
      ) : null}
    </div>
  )
}
