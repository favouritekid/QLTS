"use client"

/**
 * GĐ1b §2.2 / §6 — trang duyệt chéo tạm thời của CÁN BỘ được cấp quyền.
 *
 * - Có hiện trang hay không: `eligibility.eligible` của máy chủ (không theo vai).
 * - Nút từng giấy theo `grant_id_by_action` (Codex 69): "Duyệt" chỉ khi `verify ≠ null` và gửi ĐÚNG `verify`; "Từ chối"
 *   chỉ khi `reject ≠ null` và gửi ĐÚNG `reject`. Giao diện KHÔNG tự chọn / đổi quyền.
 * - 409 `actor_not_authorized` / `version_changed`, 404 ⇒ làm mới hàng đợi + quyền.
 * - Không Đặt lại, không lịch sử, không mở hồ sơ chung (phản hồi hẹp — chỉ id).
 * - Lô chéo: theo TỪNG quyền duyệt (`grant_id_by_action.verify`), `profile_ids` = các hồ sơ đang hiện có giấy dùng
 *   quyền ấy.
 * - Dòng hiện họ tên + ngày sinh học sinh, người tư vấn, người nhận giấy, tên loại giấy (chuỗi máy chủ dựng); ô "Người tư vấn"
 *   lọc hàng đợi Ở MÁY CHỦ (đổi lọc ⇒ về trang 1). Phản hồi chỉ được TIN là đã lọc khi `applied_filter` khớp lựa chọn.
 * - Mọi nút thao tác (Duyệt lô, Duyệt, Từ chối) bị KHOÁ khi hàng đang hiện không phải của lựa chọn hiện tại: đang tải trang /
 *   bộ lọc mới (hàng cũ còn hiện), phản hồi không khớp bộ lọc, hoặc truy vấn lỗi. Hết lỗi / phản hồi khớp ⇒ mở.
 * - Khoá ấy đi VÀO cả hộp đang mở (Codex rà mã M4): hàng đợi có thể làm mới khi hộp đang mở (sự kiện lô xong làm mới hàng đợi)
 *   ⇒ nút gửi trong hộp "Từ chối" và hộp lô (Xem trước / Duyệt) cũng khoá theo, mở lại khi hàng đợi khớp. Tập hồ sơ của hộp lô
 *   CHỤP lúc bấm mở (lúc đó nút chỉ bấm được khi hàng khớp lựa chọn) — hàng đợi đổi sau đó không đổi tập gửi đi.
 * - THẺ HỒ SƠ: hàng đợi chia trang theo HỒ SƠ (`page_by=profile`, 10 hồ sơ một trang); mỗi hồ sơ là một thẻ cha (họ tên, ngày
 *   sinh, người tư vấn, trạng thái) chứa các thẻ con (giấy: tên loại, người nhận, hình thức lúc nhận, Duyệt / Từ chối). Nút cha
 *   "Duyệt cả hồ sơ" mở hộp `ProfileVerifyDialog`, chỉ có khi cả hồ sơ dùng MỘT quyền duyệt và máy chủ đang ở chế độ hồ sơ
 *   (`isProfilePaged`); máy chủ cũ / phản hồi lệch ⇒ vẫn nhóm để hiện, không nút cha, chia trang theo số giấy.
 * - Trang vượt cuối (hàng đợi ngắn đi khi đang ở trang sau): CHỈ khi phản hồi thành công, đúng trang, đúng bộ lọc, hết placeholder
 *   ⇒ về trang cuối; đặt lại bộ lọc xét trước và thắng.
 */
import { useId, useState } from "react"
import axios from "axios"
import { toast } from "sonner"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import {
  useCrossReviewEligibility,
  useCrossReviewQueue,
  useCrossReviewReject,
  useCrossReviewVerify,
} from "@/hooks/document-review/useCrossReview"
import { useProfileVerifyBox } from "@/hooks/document-review/useProfileVerifyBox"
import {
  appliedFilterMatches,
  CROSS_QUEUE_TEXT,
  counselorOptionLabel,
  counselorOptionValue,
  documentTypeName,
  filterToOptionValue,
  groupByProfile,
  isNoQueueFilter,
  isProfilePaged,
  NO_QUEUE_FILTER,
  optionValueToFilter,
  profileHeadline,
  queueTotalPages,
  receiverLine,
  sameQueueFilter,
  snapshotOf,
  validQueueFilter,
  type ProfileGroup,
} from "@/lib/document-review/cross-queue"
import { describeCrossActionError, formatDateTimeVN, formatLabel } from "@/lib/document-review/messages"
import { getStatusConfig } from "@/lib/status-config"
import type { CrossReviewAppliedFilter, CrossReviewQueueItem } from "@/lib/zod/document-review"

import { BatchListPanel } from "../bulk/BatchListPanel"
import { BatchStatusPanel } from "../bulk/BatchStatusPanel"
import { BulkVerifyDialog } from "../bulk/BulkVerifyDialog"
import { ProfileVerifyDialog } from "./ProfileVerifyDialog"

function RejectCrossDialog({ item, locked, onClose }: { item: CrossReviewQueueItem; locked: boolean; onClose: () => void }) {
  const reasonId = useId()
  const [reason, setReason] = useState("")
  const [error, setError] = useState<string | null>(null)
  const reject = useCrossReviewReject()
  const grantId = item.grant_id_by_action.reject
  const trimmed = reason.trim()

  const submit = () => {
    if (grantId === null || !trimmed || reject.isPending || locked) return
    setError(null)
    reject.mutate(
      {
        grant_id: grantId,
        profile_id: item.profile_id,
        document_row_id: item.document_row_id,
        expected_row_version: item.row_version,
        reason: trimmed,
      },
      {
        onSuccess: () => {
          toast.success("Đã từ chối giấy")
          onClose()
        },
        onError: (e) => {
          const v = describeCrossActionError(e)
          if (v.kind === "refresh_queue") {
            toast.warning(v.message)
            onClose()
          } else setError(v.message)
        },
      },
    )
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Từ chối giấy (duyệt chéo)</DialogTitle>
          <DialogDescription>
            {profileHeadline(item)} · {documentTypeName(item) ?? `giấy #${item.document_row_id}`}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          <Label htmlFor={reasonId}>Lý do từ chối (bắt buộc)</Label>
          <Textarea
            id={reasonId}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            maxLength={500}
            autoComplete="off"
            rows={3}
            disabled={reject.isPending}
          />
        </div>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        {locked && (
          <p role="status" className="text-sm text-muted-foreground" data-testid="hop-tu-choi-bi-khoa">
            {CROSS_QUEUE_TEXT.dialogLocked}
          </p>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={reject.isPending}>
            Huỷ
          </Button>
          <Button variant="destructive" onClick={submit} disabled={!trimmed || reject.isPending || locked}>
            {reject.isPending ? "Đang từ chối…" : "Từ chối"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

const SELECT_CLASS = "h-10 w-full rounded-md border border-input bg-background px-2 text-sm sm:w-auto md:h-9"

/** Lựa chọn của người xem: bộ lọc người tư vấn + số trang (đổi lọc ⇒ về trang 1, nên hai thứ đi cùng nhau). */
interface QueueView {
  filter: CrossReviewAppliedFilter
  page: number
}

export function CrossReviewClient() {
  const filterId = useId()
  const eligibility = useCrossReviewEligibility()
  const eligible = eligibility.data?.eligible === true
  const [view, setView] = useState<QueueView>({ filter: NO_QUEUE_FILTER, page: 1 })
  const queue = useCrossReviewQueue(eligible, view.page, view.filter)
  // Lựa chọn không còn trong ô chọn (người ấy hết giấy chờ) hoặc máy chủ không còn trả danh sách (bản cũ) ⇒ về "Tất cả", trang 1
  // (khuôn `selectedIdIn` của `CrossReviewGrantsClient`): thứ hiện trên ô chọn luôn bằng thứ được gửi đi.
  const validFilter = validQueueFilter(view.filter, queue.data)
  if (!sameQueueFilter(validFilter, view.filter)) {
    setView({ filter: NO_QUEUE_FILTER, page: 1 })
  } else if (
    queue.isSuccess &&
    !queue.isPlaceholderData &&
    queue.data.page === view.page &&
    appliedFilterMatches(queue.data, view.filter) &&
    view.page > queueTotalPages(queue.data)
  ) {
    // Trang vượt cuối (hàng đợi ngắn đi khi đang ở trang sau): chỉ khi phản hồi THÀNH CÔNG, ĐÚNG trang, ĐÚNG bộ lọc, hết
    // placeholder — lỗi làm mới giữ dữ liệu cũ không được làm đổi trang. Đặt lại bộ lọc ở nhánh trên thắng nhánh này.
    setView({ filter: view.filter, page: queueTotalPages(queue.data) })
  }
  const verify = useCrossReviewVerify()
  const profileBox = useProfileVerifyBox()
  const [rejecting, setRejecting] = useState<CrossReviewQueueItem | null>(null)
  // Hộp lô: quyền + tập hồ sơ CHỤP lúc bấm mở (không tính lại từ hàng đợi đang hiện khi hộp đã mở)
  const [bulk, setBulk] = useState<{ grantId: number; profileIds: number[] } | null>(null)
  const [selectedBatch, setSelectedBatch] = useState<string | null>(null)
  const [busyRow, setBusyRow] = useState<number | null>(null)

  // Codex L2 lượt 2 SỬA 1: chờ theo `isPending` ("CHƯA có câu trả lời"), KHÔNG `isLoading` (= chờ VÀ đang tải). Trước cổng
  // hydrate truy vấn bị tắt (`useCrossReviewEligibility`) ⇒ `isLoading` sai ⇒ trang từng nháy "Bạn chưa có quyền…" (vẽ ở máy
  // chủ thì kéo tới khi hydrate xong). "Không quyền" chỉ hiện khi máy chủ ĐÃ trả `eligible ≠ true`.
  if (eligibility.isPending) return <p className="text-sm text-muted-foreground">Đang kiểm quyền duyệt chéo…</p>
  if (eligibility.isError) {
    return (
      <p role="alert" className="text-sm text-destructive">
        Không kiểm được quyền duyệt chéo — thử lại sau.
      </p>
    )
  }
  if (!eligible) {
    return (
      <p className="text-sm text-muted-foreground" data-testid="khong-co-quyen-cheo">
        Bạn chưa có quyền duyệt chéo còn hiệu lực. Quyền do Admin cấp theo từng cán bộ, đơn vị và thao tác.
      </p>
    )
  }

  const items = queue.data?.items ?? []
  const totalPages = queue.data ? queueTotalPages(queue.data) : 1
  // Chế độ hồ sơ: máy chủ nói `page_by = profile` và có `total_profiles` hợp lệ. Mọi thứ riêng của chế độ này (nút cha, đếm trang
  // theo hồ sơ, hộp "Duyệt cả hồ sơ") theo CHÍNH giá trị này — không tính lại ở chỗ thứ hai.
  const profilePaged = queue.data !== undefined && isProfilePaged(queue.data)
  const queueForbidden =
    axios.isAxiosError(queue.error) && (queue.error.response?.status === 403 || queue.error.response?.status === 404)
  // Hàng đang hiện có PHẢI là của lựa chọn hiện tại thì mới được thao tác: không phải placeholder của lượt trước (đổi trang /
  // bộ lọc, hàng cũ còn hiện cho đỡ nháy), phản hồi chứng minh được là đã lọc đúng, truy vấn không lỗi (lỗi làm mới sau thao tác
  // vẫn giữ hàng cũ). Máy chủ cũ bỏ qua tham số lạ ⇒ thiếu `applied_filter` thì không bao giờ được tin là đã lọc.
  const rowsMatchSelection =
    queue.data !== undefined && !queue.isPlaceholderData && appliedFilterMatches(queue.data, view.filter)
  const actionsLocked = queue.isError || !rowsMatchSelection
  const queueLoading = !queue.isError && actionsLocked
  // H2 — hộp "Duyệt cả hồ sơ" khoá khi hàng lệch / lỗi (`actionsLocked`), mất chế độ hồ sơ, hoặc hàng đợi CÙNG trang đang tải lại
  // nền (`isFetching` mà không phải placeholder): hàng đang hiện có thể đã cũ — đúng câu báo "Hàng đợi phía sau đang tải lại".
  const profileBoxLocked = actionsLocked || !profilePaged || queue.isFetching
  const counselorOptions = queue.data?.counselors ?? []
  // nhóm hồ sơ theo quyền DUYỆT mà máy chủ chọn cho từng giấy (trình bày, không chọn quyền)
  const byVerifyGrant = new Map<number, Set<number>>()
  for (const it of items) {
    const g = it.grant_id_by_action.verify
    if (g === null) continue
    if (!byVerifyGrant.has(g)) byVerifyGrant.set(g, new Set())
    byVerifyGrant.get(g)?.add(it.profile_id)
  }
  const grantsById = new Map((eligibility.data?.grants ?? []).map((g) => [g.grant_id, g]))
  const groups = groupByProfile(items)

  const changeFilter = (value: string) => setView({ filter: optionValueToFilter(value), page: 1 })
  const goToPage = (target: number) => setView({ filter: view.filter, page: target })

  // Nút cha: bấm (sự kiện) ⇒ chụp ảnh thẻ + xem trước. Chỉ khi hàng đang hiện là của lựa chọn hiện tại và ở chế độ hồ sơ.
  const openProfile = (group: ProfileGroup) => {
    if (group.verifyGrant === null || actionsLocked || !profilePaged) return
    profileBox.open(snapshotOf(group, group.verifyGrant))
  }

  const doVerify = (it: CrossReviewQueueItem) => {
    const grantId = it.grant_id_by_action.verify
    if (grantId === null || verify.isPending || actionsLocked) return
    setBusyRow(it.document_row_id)
    verify.mutate(
      {
        grant_id: grantId,
        profile_id: it.profile_id,
        document_row_id: it.document_row_id,
        expected_row_version: it.row_version,
      },
      {
        onSuccess: () => toast.success("Đã duyệt giấy"),
        onError: (e) => toast.warning(describeCrossActionError(e).message),
        onSettled: () => setBusyRow(null),
      },
    )
  }

  return (
    <div className="space-y-6">
      <section className="space-y-2">
        <h2 className="text-lg font-semibold">Quyền đang có</h2>
        <ul className="space-y-1 text-sm" data-testid="quyen-cheo-dang-co">
          {(eligibility.data?.grants ?? []).map((g) => (
            <li key={g.grant_id}>
              Quyền #{g.grant_id} · đơn vị #{g.unit_id} ·{" "}
              {[g.allow_verify ? "duyệt" : null, g.allow_reject ? "từ chối" : null].filter(Boolean).join(", ")} · hết hạn{" "}
              {formatDateTimeVN(g.expires_at)}
            </li>
          ))}
        </ul>
      </section>

      <section className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-lg font-semibold">Giấy chờ duyệt chéo</h2>
          {[...byVerifyGrant.entries()].map(([g, profiles]) => (
            <Button
              key={g}
              size="sm"
              variant="outline"
              onClick={() => setBulk({ grantId: g, profileIds: [...profiles] })}
              disabled={actionsLocked}
            >
              Duyệt lô theo quyền #{g}
              {grantsById.get(g) ? ` (đơn vị #${grantsById.get(g)?.unit_id})` : ""} · {profiles.size} hồ sơ
            </Button>
          ))}
        </div>
        {counselorOptions.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <Label htmlFor={filterId}>{CROSS_QUEUE_TEXT.filterLabel}</Label>
            <select
              id={filterId}
              className={SELECT_CLASS}
              value={filterToOptionValue(view.filter)}
              onChange={(e) => changeFilter(e.target.value)}
              data-testid="loc-nguoi-tu-van"
            >
              <option value="">{CROSS_QUEUE_TEXT.all}</option>
              {counselorOptions.map((o) => (
                <option key={counselorOptionValue(o)} value={counselorOptionValue(o)}>
                  {counselorOptionLabel(o, counselorOptions)}
                </option>
              ))}
            </select>
          </div>
        )}
        {queueLoading && (
          <p className="text-sm text-muted-foreground" data-testid="hang-doi-dang-tai">
            {CROSS_QUEUE_TEXT.loading}
          </p>
        )}
        {queue.isError && (
          <div className="flex flex-wrap items-center gap-2" data-testid="hang-doi-loi">
            <p role="alert" className="text-sm text-destructive">
              {queueForbidden ? CROSS_QUEUE_TEXT.errorForbidden : CROSS_QUEUE_TEXT.errorGeneric}
            </p>
            <Button size="sm" variant="outline" onClick={() => void queue.refetch()} disabled={queue.isFetching}>
              {CROSS_QUEUE_TEXT.reload}
            </Button>
            {!isNoQueueFilter(view.filter) && (
              <Button size="sm" variant="outline" onClick={() => changeFilter("")}>
                {CROSS_QUEUE_TEXT.clearFilter}
              </Button>
            )}
          </div>
        )}
        {queue.isSuccess && rowsMatchSelection && items.length === 0 && (
          <p className="text-sm text-muted-foreground">Không có giấy nào chờ duyệt chéo.</p>
        )}
        {groups.length > 0 && (
          <ul className="space-y-3" data-testid="hang-doi-cheo">
            {groups.map((group) => (
              <li
                key={group.profileId}
                className="space-y-2 rounded-md border p-2 text-sm"
                data-testid="the-ho-so-cheo"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="break-words font-medium">{group.headline}</div>
                    {group.counselorLine && (
                      <div className="break-words text-xs text-muted-foreground">{group.counselorLine}</div>
                    )}
                    <div className="text-xs text-muted-foreground">
                      Hồ sơ <Badge variant="outline">{getStatusConfig(group.profileStatus).label}</Badge>
                    </div>
                  </div>
                  {profilePaged && group.verifyGrant !== null && (
                    <Button size="sm" onClick={() => openProfile(group)} disabled={actionsLocked}>
                      {CROSS_QUEUE_TEXT.verifyProfile}
                    </Button>
                  )}
                </div>
                <ul className="divide-y rounded-md border">
                  {group.children.map((it) => {
                    const receiver = receiverLine(it)
                    const docName = documentTypeName(it)
                    return (
                      <li
                        key={it.document_row_id}
                        className="flex flex-wrap items-center justify-between gap-2 p-2"
                        data-testid="the-giay-cheo"
                      >
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <div className="break-words">{docName ?? `giấy #${it.document_row_id}`}</div>
                          {receiver && <div className="break-words text-xs text-muted-foreground">{receiver}</div>}
                          <div className="text-xs text-muted-foreground">
                            Hình thức lúc nhận: {formatLabel(it.actual_submission_format)}
                          </div>
                        </div>
                        <div className="flex gap-2">
                          {it.grant_id_by_action.verify !== null && (
                            <Button
                              size="sm"
                              onClick={() => doVerify(it)}
                              disabled={verify.isPending || actionsLocked}
                              aria-label={`Duyệt giấy ${docName ?? `#${it.document_row_id}`} của hồ sơ #${it.profile_id}`}
                            >
                              {busyRow === it.document_row_id ? "Đang duyệt…" : "Duyệt"}
                            </Button>
                          )}
                          {it.grant_id_by_action.reject !== null && (
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => setRejecting(it)}
                              disabled={actionsLocked}
                              aria-label={`Từ chối giấy ${docName ?? `#${it.document_row_id}`} của hồ sơ #${it.profile_id}`}
                            >
                              Từ chối
                            </Button>
                          )}
                        </div>
                      </li>
                    )
                  })}
                </ul>
              </li>
            ))}
          </ul>
        )}
        {queue.data && totalPages > 1 && (
          <div className="flex items-center gap-2 text-sm" data-testid="phan-trang-cheo">
            <Button size="sm" variant="outline" onClick={() => goToPage(Math.max(1, view.page - 1))} disabled={view.page <= 1}>
              Trang trước
            </Button>
            <span data-testid="dem-trang-cheo">
              {profilePaged
                ? `Trang ${queue.data.page}/${totalPages} · ${queue.data.total_profiles} hồ sơ · ${queue.data.total_count} giấy`
                : `Trang ${queue.data.page}/${totalPages} · ${queue.data.total_count} giấy`}
            </span>
            <Button
              size="sm"
              variant="outline"
              onClick={() => goToPage(Math.min(totalPages, view.page + 1))}
              disabled={view.page >= totalPages}
            >
              Trang sau
            </Button>
          </div>
        )}
      </section>

      <section className="space-y-2">
        <h2 className="text-lg font-semibold">Lô duyệt chéo của tôi</h2>
        {selectedBatch && (
          <div className="space-y-2 rounded-md border p-4">
            <div className="flex justify-end">
              <Button size="sm" variant="ghost" onClick={() => setSelectedBatch(null)}>
                Đóng
              </Button>
            </div>
            <BatchStatusPanel key={selectedBatch} endpoint={{ mode: "cross" }} batchId={selectedBatch} />
          </div>
        )}
        <BatchListPanel endpoint={{ mode: "cross" }} scope="mine" onSelect={setSelectedBatch} />
      </section>

      {rejecting && <RejectCrossDialog item={rejecting} locked={actionsLocked} onClose={() => setRejecting(null)} />}
      {profileBox.box !== null && (
        <ProfileVerifyDialog
          key={profileBox.box.token}
          box={profileBox.box}
          locked={profileBoxLocked}
          onRetry={profileBox.retry}
          onClose={profileBox.close}
        />
      )}
      {bulk !== null && (
        <BulkVerifyDialog
          open
          onOpenChange={(v) => {
            if (!v) setBulk(null)
          }}
          endpoint={{ mode: "cross", grantId: bulk.grantId }}
          selection={{ kind: "profiles", profileIds: bulk.profileIds }}
          title={`Duyệt lô theo quyền #${bulk.grantId}`}
          scopeLabel={`${bulk.profileIds.length} hồ sơ đang hiện trong hàng đợi lúc mở hộp, dùng quyền này`}
          blockedReason={actionsLocked ? CROSS_QUEUE_TEXT.dialogLocked : null}
        />
      )}
    </div>
  )
}
