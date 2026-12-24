"use client"

import { Badge } from "@/components/ui/badge"
import { formatDateTimeVN } from "@/lib/document-review/messages"
import {
  NO_RUN_YET,
  runOutdatedBadge,
  runStatusLabel,
  tabCountEntries,
} from "@/lib/review-sessions/messages"
import type { ReviewRunSummary } from "@/lib/zod/review-sessions"

/**
 * Lượt kiểm gần nhất của một lần xét (`latest_run` của E2 / E3): trạng thái + lúc xong + số theo tab của MÁY CHỦ + nhãn "Cấu hình
 * đã đổi" khi máy chủ trả `config_changed_since_run` (cờ tính lúc GET — query E2 / E3 không giữ bản cũ, xem hook). Không tự
 * tính / cộng số nào.
 *
 * Mục 43 + S1: nhãn qua `runOutdatedBadge` (một chỗ quyết) — lần xét đã huỷ ⇒ KHÔNG nhãn (huỷ tăng `version` nên cờ luôn bật).
 * `session` là lần xét chứa lượt này (E3 ở trang chi tiết; dòng E2 ở danh sách — chỉ cần `status`).
 */
export function LatestRunSummary({
  run,
  session,
  testId,
}: {
  run: ReviewRunSummary | null
  session: { status: string; available_actions?: readonly string[] }
  testId: string
}) {
  if (!run) {
    return (
      <span className="text-muted-foreground" data-testid={testId}>
        {NO_RUN_YET}
      </span>
    )
  }
  const counts = tabCountEntries(run.tab_counts)
  const outdated = runOutdatedBadge(session, run)
  return (
    <div className="space-y-1 text-sm" data-testid={testId}>
      <div>
        {runStatusLabel(run.status)}
        {run.finished_at ? ` · ${formatDateTimeVN(run.finished_at)}` : null}
      </div>
      {counts.length ? (
        <div className="text-muted-foreground">{counts.map((c) => `${c.label} ${c.count}`).join(" · ")}</div>
      ) : null}
      {outdated !== null ? (
        <Badge variant="warning" data-testid={`${testId}-cau-hinh-doi`}>
          {outdated}
        </Badge>
      ) : null}
    </div>
  )
}
