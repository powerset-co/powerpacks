import { useQuery } from "@tanstack/react-query"

import { fetchTasks, TASKS_KEY } from "@/lib/api/tasks"

const RUNNING_POLL_MS = 3_000
const IDLE_POLL_MS = 60_000

/** Custom scheduled tasks and their run history. Polls every 3s while any task is active. */
export function useTasks() {
  return useQuery({
    queryKey: TASKS_KEY,
    queryFn: ({ signal }) => fetchTasks(signal),
    refetchInterval: (query) => {
      const data = query.state.data
      if (!data) return IDLE_POLL_MS
      const anyRunning = data.refresh_running || data.tasks.some((task) => task.running_run !== null)
      return anyRunning ? RUNNING_POLL_MS : IDLE_POLL_MS
    },
    retry: false,
  })
}
