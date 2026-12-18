"use client"

/**
 * GĐ1b §6 (C9, C11) — Admin cấp / thu hồi / xem quyền duyệt chéo tạm thời.
 * Cấp theo TỪNG cán bộ được nêu tên, theo đơn vị + thao tác; hạn tối đa 14 ngày, lý do bắt buộc; không gia hạn — cấp lại
 * là dòng mới có lý do; chỉ thu hồi, không xoá. Mọi luật do MÁY CHỦ kiểm (422 / 403); giao diện không suy vai —
 * không phải Admin ⇒ máy chủ từ chối ⇒ trang báo.
 */
import { useId, useMemo, useState } from "react"
import { toast } from "sonner"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import {
  useCreateCrossReviewGrant,
  useCrossReviewGrants,
  useRevokeCrossReviewGrant,
} from "@/hooks/document-review/useCrossReview"
import { useAdminUsersList } from "@/hooks/useAdminUsers"
import { useOrganizationUnits } from "@/hooks/useOrganization"
import { describeGrantError, formatDateTimeVN } from "@/lib/document-review/messages"
import { flattenUnitOptions } from "@/lib/document-review/unit-options"
import { useDebouncedValue } from "@/lib/hooks/use-debounced-value"
import { userRef } from "@/lib/review-sessions/messages"
import { unitRef } from "@/lib/review-sessions/row-labels"
import type { CrossReviewGrant } from "@/lib/zod/document-review"

const SELECT_CLASS = "h-10 w-full rounded-md border border-input bg-background px-2 text-sm md:h-9"

/**
 * Q7 (owner 26-11): chọn cán bộ / đơn vị THEO TÊN thay vì gõ mã. Danh sách lấy từ API có sẵn của màn quản trị
 * (`GET /api/admin/users` — tìm theo tên, chỉ tài khoản đang hoạt động; `GET /api/organization-units`). Máy chủ vẫn là chốt
 * (người được cấp / đơn vị sai ⇒ 422 / 403 như cũ). Câu chữ: owner duyệt 26-11 (R12, nguyên văn cả 10 câu).
 */
export const GRANT_PICKER_TEXT = {
  granteeLabel: "Cán bộ được cấp",
  granteeSearchLabel: "Tìm cán bộ theo tên hoặc tên đăng nhập",
  granteePlaceholder: "Chọn cán bộ",
  granteeEmpty: "Không tìm thấy cán bộ nào",
  unitLabel: "Đơn vị được duyệt chéo",
  unitPlaceholder: "Chọn đơn vị",
  loading: "Đang tải…",
  /** Lỗi tải danh sách chọn (không in câu kỹ thuật). */
  listError: "Không tải được danh sách — tải lại trang rồi thử lại.",
  /** Dòng lý do thu hồi trong danh sách quyền. */
  revokeReasonPrefix: "lý do thu hồi:",
} as const

/** "Họ tên (tên đăng nhập)"; thiếu họ tên ⇒ tên đăng nhập (câu thứ 10 của R12, owner duyệt 26-11). */
export function granteeOptionLabel(u: { full_name?: string | null; username: string }): string {
  const name = u.full_name?.trim()
  return name ? `${name} (${u.username})` : u.username
}

/** `datetime-local` (giờ Việt Nam, không DST) ⇒ ISO có độ lệch +07:00. Trả `null` khi trống / sai dạng. */
export function vnLocalToIso(value: string): string | null {
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value) ? `${value}:00+07:00` : null
}

function positiveInt(v: string): number | null {
  if (!/^\d+$/.test(v.trim())) return null
  const n = Number(v.trim())
  return Number.isSafeInteger(n) && n > 0 ? n : null
}

/**
 * MỘT nguồn cho "lựa chọn hợp lệ" của ô chọn: mã đã chọn CÒN trong danh sách đang hiện ⇒ mã đó, ngược lại `null`.
 * Danh sách đổi sau khi chọn (tải lại, đơn vị ngừng hoạt động, ô tìm cán bộ gõ chữ mới) thì mã cũ không còn được gửi đi và
 * ô hiện lại dòng trống — thứ hiện trên màn hình luôn bằng thứ được gửi. Máy chủ không kiểm `is_active` của đơn vị
 * nên giao diện không được để mã cũ lọt qua.
 */
function selectedIdIn(value: string, options: readonly { id: number }[]): number | null {
  const id = positiveInt(value)
  return id !== null && options.some((o) => o.id === id) ? id : null
}

function CreateGrantForm() {
  const baseId = useId()
  const [grantee, setGrantee] = useState("")
  const [granteeSearch, setGranteeSearch] = useState("")
  const [unit, setUnit] = useState("")
  const [allowVerify, setAllowVerify] = useState(true)
  const [allowReject, setAllowReject] = useState(false)
  const [expires, setExpires] = useState("")
  const [reason, setReason] = useState("")
  const [error, setError] = useState<string | null>(null)
  const create = useCreateCrossReviewGrant()
  const debouncedSearch = useDebouncedValue(granteeSearch.trim(), 300)
  const users = useAdminUsersList({
    page: 1,
    page_size: 50,
    status: "active",
    search: debouncedSearch || undefined,
  })
  const units = useOrganizationUnits()
  const userOptions = users.data?.users ?? []
  // `units.data` chỉ là mảng đơn vị GỐC (đơn vị con nằm trong `children`); quyền khớp đúng mã đơn vị ⇒ phải phẳng hoá cây.
  const unitOptions = useMemo(() => flattenUnitOptions(units.data), [units.data])

  // Hai biến này là NGUỒN DUY NHẤT của thứ được gửi: `canSubmit`, `submit()` và giá trị hiện ở hai ô `<select>` đều đọc chúng.
  // Không đặt lại state `grantee` / `unit` khi lựa chọn mất hiệu lực: giá trị suy ra đã đủ để khoá nút và hiện ô trống,
  // và mã quay lại danh sách (xoá ô tìm) thì lựa chọn cũ hiện lại, không phải chọn lại.
  const granteeId = selectedIdIn(grantee, userOptions)
  const unitId = selectedIdIn(unit, unitOptions)
  const expiresIso = vnLocalToIso(expires)
  const canSubmit =
    granteeId !== null &&
    unitId !== null &&
    expiresIso !== null &&
    (allowVerify || allowReject) &&
    reason.trim().length > 0 &&
    !create.isPending

  const submit = () => {
    if (!canSubmit || granteeId === null || unitId === null || expiresIso === null) return
    setError(null)
    create.mutate(
      {
        grantee_user_id: granteeId,
        unit_id: unitId,
        allow_verify: allowVerify,
        allow_reject: allowReject,
        expires_at: expiresIso,
        reason: reason.trim(),
      },
      {
        onSuccess: () => {
          toast.success("Đã cấp quyền duyệt chéo")
          setReason("")
        },
        onError: (e) => setError(describeGrantError(e)),
      },
    )
  }

  return (
    <section className="space-y-3 rounded-md border p-4" data-testid="cap-quyen-cheo">
      <h2 className="text-lg font-semibold">Cấp quyền mới</h2>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <Label htmlFor={`${baseId}-tim-nguoi`}>{GRANT_PICKER_TEXT.granteeSearchLabel}</Label>
          <Input
            id={`${baseId}-tim-nguoi`}
            value={granteeSearch}
            onChange={(e) => setGranteeSearch(e.target.value)}
            autoComplete="off"
          />
          <Label htmlFor={`${baseId}-nguoi`}>{GRANT_PICKER_TEXT.granteeLabel}</Label>
          <select
            id={`${baseId}-nguoi`}
            className={SELECT_CLASS}
            value={granteeId === null ? "" : String(granteeId)}
            onChange={(e) => setGrantee(e.target.value)}
            data-testid="chon-nguoi-duoc-cap"
          >
            <option value="">
              {users.isLoading
                ? GRANT_PICKER_TEXT.loading
                : userOptions.length === 0
                  ? GRANT_PICKER_TEXT.granteeEmpty
                  : GRANT_PICKER_TEXT.granteePlaceholder}
            </option>
            {userOptions.map((u) => (
              <option key={u.id} value={String(u.id)}>
                {granteeOptionLabel(u)}
              </option>
            ))}
          </select>
          {users.isError && <p className="text-xs text-destructive">{GRANT_PICKER_TEXT.listError}</p>}
        </div>
        <div className="space-y-1">
          <Label htmlFor={`${baseId}-don-vi`}>{GRANT_PICKER_TEXT.unitLabel}</Label>
          <select
            id={`${baseId}-don-vi`}
            className={SELECT_CLASS}
            value={unitId === null ? "" : String(unitId)}
            onChange={(e) => setUnit(e.target.value)}
            data-testid="chon-don-vi-duyet-cheo"
          >
            <option value="">{units.isLoading ? GRANT_PICKER_TEXT.loading : GRANT_PICKER_TEXT.unitPlaceholder}</option>
            {unitOptions.map((ou) => (
              <option key={ou.id} value={String(ou.id)}>
                {ou.label}
              </option>
            ))}
          </select>
          {units.isError && <p className="text-xs text-destructive">{GRANT_PICKER_TEXT.listError}</p>}
        </div>
        <div className="space-y-1">
          <Label htmlFor={`${baseId}-han`}>Hết hạn (giờ Việt Nam, tối đa 14 ngày)</Label>
          <Input
            id={`${baseId}-han`}
            type="datetime-local"
            value={expires}
            onChange={(e) => setExpires(e.target.value)}
          />
        </div>
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium">Thao tác được phép</legend>
          <div className="flex items-center gap-2">
            <Checkbox id={`${baseId}-duyet`} checked={allowVerify} onCheckedChange={(v) => setAllowVerify(v === true)} />
            <Label htmlFor={`${baseId}-duyet`} className="font-normal">
              Duyệt
            </Label>
          </div>
          <div className="flex items-center gap-2">
            <Checkbox id={`${baseId}-tu-choi`} checked={allowReject} onCheckedChange={(v) => setAllowReject(v === true)} />
            <Label htmlFor={`${baseId}-tu-choi`} className="font-normal">
              Từ chối
            </Label>
          </div>
        </fieldset>
      </div>
      <div className="space-y-1">
        <Label htmlFor={`${baseId}-ly-do`}>Lý do cấp (bắt buộc)</Label>
        <Textarea
          id={`${baseId}-ly-do`}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          maxLength={500}
          autoComplete="off"
          rows={2}
        />
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <Button onClick={submit} disabled={!canSubmit}>
        {create.isPending ? "Đang cấp…" : "Cấp quyền"}
      </Button>
    </section>
  )
}

function RevokeDialog({ grant, onClose }: { grant: CrossReviewGrant; onClose: () => void }) {
  const reasonId = useId()
  const [reason, setReason] = useState("")
  const [error, setError] = useState<string | null>(null)
  const revoke = useRevokeCrossReviewGrant()
  const trimmed = reason.trim()

  const submit = () => {
    if (!trimmed || revoke.isPending) return
    setError(null)
    revoke.mutate(
      { grantId: grant.id, reason: trimmed },
      {
        onSuccess: () => {
          toast.success(`Đã thu hồi quyền #${grant.id}`)
          onClose()
        },
        onError: (e) => setError(describeGrantError(e)),
      },
    )
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Thu hồi quyền #{grant.id}</DialogTitle>
          <DialogDescription>Thu hồi có hiệu lực ngay; quyền không bị xoá, vẫn còn trong lịch sử.</DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          <Label htmlFor={reasonId}>Lý do thu hồi (bắt buộc)</Label>
          <Textarea
            id={reasonId}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            maxLength={500}
            autoComplete="off"
            rows={3}
            disabled={revoke.isPending}
          />
        </div>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={revoke.isPending}>
            Huỷ
          </Button>
          <Button variant="destructive" onClick={submit} disabled={!trimmed || revoke.isPending}>
            {revoke.isPending ? "Đang thu hồi…" : "Thu hồi"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function CrossReviewGrantsClient() {
  const activeId = useId()
  const [activeOnly, setActiveOnly] = useState(true)
  const grants = useCrossReviewGrants(activeOnly ? { active: true } : {})
  const [revoking, setRevoking] = useState<CrossReviewGrant | null>(null)

  if (grants.isError) {
    return (
      <p role="alert" className="text-sm text-destructive" data-testid="quyen-cheo-loi">
        {describeGrantError(grants.error)}
      </p>
    )
  }

  return (
    <div className="space-y-6">
      <CreateGrantForm />
      <section className="space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-lg font-semibold">Quyền đã cấp</h2>
          <div className="flex items-center gap-2">
            <Checkbox id={activeId} checked={activeOnly} onCheckedChange={(v) => setActiveOnly(v === true)} />
            <Label htmlFor={activeId} className="font-normal">
              Chỉ quyền còn hiệu lực
            </Label>
          </div>
        </div>
        {grants.isLoading && <p className="text-sm text-muted-foreground">Đang tải…</p>}
        {grants.data && grants.data.length === 0 && (
          <p className="text-sm text-muted-foreground">Chưa có quyền nào.</p>
        )}
        {grants.data && grants.data.length > 0 && (
          <ul className="divide-y rounded-md border" data-testid="danh-sach-quyen-cheo">
            {grants.data.map((g) => (
              <li key={g.id} className="flex flex-wrap items-center justify-between gap-2 p-2 text-sm">
                <div className="space-y-0.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">Quyền #{g.id}</span>
                    {/* R14 (owner 26-11), khuôn S3/S7 — MỘT nguồn: họ tên máy chủ trả, trống ⇒ "Người dùng #id" (`userRef`);
                        tên của CHÍNH đơn vị (ngừng hoạt động vẫn là tên, không nhãn), trống ⇒ "Đơn vị #id" (`unitRef`). */}
                    <span data-testid={`quyen-cheo-ai-${g.id}`}>
                      {userRef(g.grantee_user_id, g.grantee_full_name)} · {unitRef(g.unit_id, g.unit_name)}
                    </span>
                    {g.allow_verify && <Badge variant="outline">Duyệt</Badge>}
                    {g.allow_reject && <Badge variant="outline">Từ chối</Badge>}
                    {g.is_active ? (
                      <Badge variant="success">Còn hiệu lực</Badge>
                    ) : g.revoked_at ? (
                      <Badge variant="secondary">Đã thu hồi</Badge>
                    ) : (
                      <Badge variant="secondary">Hết hiệu lực</Badge>
                    )}
                  </div>
                  {/* Mục 48 (R120: câu theo kế hoạch menu + P2 §4.3, khuôn "Tạo bởi … lúc …" của lần xét) — "ai cấp, ai thu hồi":
                      họ tên máy chủ trả (`granted_by_full_name` / `revoked_by_full_name`), trống ⇒ "Người dùng #id" (`userRef` — MỘT
                      nguồn với người được cấp ở trên). */}
                  <div className="text-xs text-muted-foreground" data-testid={`quyen-cheo-cap-${g.id}`}>
                    Cấp bởi {userRef(g.granted_by_user_id, g.granted_by_full_name)} lúc {formatDateTimeVN(g.granted_at)} · hết hạn{" "}
                    {formatDateTimeVN(g.expires_at)} · lý do: {g.reason}
                    {g.revoked_at ? (
                      <span data-testid={`quyen-cheo-thu-hoi-${g.id}`}>
                        {` · Thu hồi bởi ${userRef(g.revoked_by_user_id, g.revoked_by_full_name)} lúc ${formatDateTimeVN(g.revoked_at)}`}
                      </span>
                    ) : null}
                    {g.revoke_reason ? (
                      <span data-testid={`ly-do-thu-hoi-${g.id}`}>
                        {` · ${GRANT_PICKER_TEXT.revokeReasonPrefix} ${g.revoke_reason}`}
                      </span>
                    ) : null}
                  </div>
                </div>
                {g.is_active && (
                  <Button size="sm" variant="outline" onClick={() => setRevoking(g)} aria-label={`Thu hồi quyền #${g.id}`}>
                    Thu hồi
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
      {revoking && <RevokeDialog grant={revoking} onClose={() => setRevoking(null)} />}
    </div>
  )
}
