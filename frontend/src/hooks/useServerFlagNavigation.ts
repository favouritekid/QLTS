// src/hooks/useServerFlagNavigation.ts
/**
 * Lọc thanh bên theo CỜ QUYỀN của máy chủ (F238, Codex lần 8; GĐ1b đặc tả §7 + bản 6 C2.1): mục mang `serverFlag` chỉ
 * hiện khi máy chủ trả cờ bật cho CHÍNH người gọi. Đang tải / lỗi mạng / 4xx / 5xx ⇒ ẨN (fail-closed — trang vẫn tự kiểm
 * cờ, máy chủ vẫn là chốt). Không suy theo vai.
 *
 * Mỗi cờ một endpoint, chỉ hỏi khi còn mục mang ĐÚNG cờ đó sau bộ lọc vai thô của `useAppNavigation`:
 *  - `council-documents` — `/quyen` (ít nhất một cờ bật);
 *  - `cross-review`      — `cross-review/eligibility` → `eligible`;
 *  - `document-batches`  — `bulk-verify/eligibility` → `eligible`.
 */
import { useMemo } from "react";

import { useCouncilDocumentPermissions } from "@/hooks/admin/useCouncilDocuments";
import { useBulkVerifyEligibility } from "@/hooks/document-review/useBulkVerify";
import { useCrossReviewEligibility } from "@/hooks/document-review/useCrossReview";
import { deriveServerGateState } from "@/lib/navigation/server-gate-state";
import { filterNavigationByServerFlags, navigationHasFlag } from "@/lib/navigation/visibility";
import type { NavGroup, ServerNavFlag } from "@/types/navigation";

export function useServerFlagNavigation(navigation: NavGroup[]): NavGroup[] {
  const needs = (flag: ServerNavFlag) => navigationHasFlag(navigation, flag);

  const document = useCouncilDocumentPermissions({ enabled: needs("council-documents") });
  const cross = useCrossReviewEligibility({ enabled: needs("cross-review") });
  const bulk = useBulkVerifyEligibility({ enabled: needs("document-batches") });

  // Lượt L2 (§2.7): cờ chỉ "bật" khi cổng `ready` theo luật CHUNG `deriveServerGateState` — trước đây `isSuccess` đúng cả lúc
  // làm mới đã lỗi một lần và đang chờ tự thử (T7) ⇒ cờ CŨ còn hiện. Khoá ba cờ theo người + vai — danh tính DUY
  // NHẤT `useSessionIdentity`, cùng người với menu (Codex L2 lượt 1 Q1).
  const gateOf = (q: typeof cross | typeof bulk, enabled: boolean) =>
    deriveServerGateState({
      enabled,
      status: q.status,
      fetchStatus: q.fetchStatus,
      failureCount: q.failureCount,
      isPlaceholderData: q.isPlaceholderData,
    });
  const openDocument =
    document.gate === "ready" &&
    document.state === "ready" &&
    Object.values(document.permissions).some((v) => v === true);
  const openCross = gateOf(cross, needs("cross-review")) === "ready" && cross.data?.eligible === true;
  const openBulk = gateOf(bulk, needs("document-batches")) === "ready" && bulk.data?.eligible === true;

  // Lọc bằng hàm THUẦN một nguồn (`lib/navigation/visibility.ts` — R121): cùng luật cho thanh bên, ô tìm nhanh, trang gần đây.
  return useMemo(
    () =>
      filterNavigationByServerFlags(navigation, {
        "council-documents": openDocument,
        "cross-review": openCross,
        "document-batches": openBulk,
      }),
    [navigation, openDocument, openCross, openBulk],
  );
}
