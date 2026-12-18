import type { ScheduledTask, TaskDraft, TaskTemplate } from "@/types/tasks"

export function draftFromTemplate(template: TaskTemplate): TaskDraft {
  return {
    kind: template.kind,
    name: template.name,
    description: template.description,
    enabled: true,
    frequency: template.frequency,
    interval_hours: template.interval_hours,
    time: template.time,
    weekdays: [...template.weekdays],
    day: template.day,
    run_after_refresh: template.run_after_refresh,
    config: {
      ...template.config,
      queries: template.config.queries ? [...template.config.queries] : undefined,
    },
  }
}

export function draftFromTask(task: ScheduledTask): TaskDraft {
  return {
    kind: task.kind,
    name: task.name,
    description: task.description,
    enabled: task.enabled,
    frequency: task.frequency,
    interval_hours: task.interval_hours,
    time: task.time,
    weekdays: [...task.weekdays],
    day: task.day,
    run_after_refresh: task.run_after_refresh,
    config: {
      ...task.config,
      queries: task.config.queries ? [...task.config.queries] : undefined,
    },
  }
}

export function defaultDraft(): TaskDraft {
  return {
    kind: "mine_inbox",
    name: "Scan emails for LPs",
    description: "Mine institutional LPs, family offices, and fundraising threads from Gmail.",
    enabled: true,
    frequency: "weekly",
    interval_hours: 24,
    time: "10:00",
    weekdays: [0],
    day: 1,
    run_after_refresh: true,
    config: {
      preset: "lps",
      out_slug: "scheduled-lps",
      max_groups: 1200,
      min_score: 15,
      owner_only: false,
    },
  }
}
