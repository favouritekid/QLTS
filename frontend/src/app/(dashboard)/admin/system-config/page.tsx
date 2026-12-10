/**
 * Admin page — runtime system_config key-value editor.
 *
 * Phase 3 close-out 2026-05-14: phase3_01 migration seeded
 * ``max_choices_per_profile=5`` (Q-P3-01) and Phase 1 PR-1D shipped the
 * backend admin endpoints, but the FE consumer (admin UI) was never
 * wired. Without this page admin can only mutate config via curl or
 * direct SQL.
 *
 * Keys we expect to live here:
 *   - ``max_choices_per_profile`` (int) — Phase 3 multi-NV cap
 *   - ``current_intake_year`` (int) — năm tuyển sinh hiện hành (máy chủ đọc nội bộ)
 *   - Future: ``zalo_template_approved`` / ``sms_template_approved``
 *     gating flags (Q-P3-07 follow-up)
 *
 * Gói "Tham số hệ thống chỉ Admin đọc" (owner Q-SC-1 = C, Q-SC-2, 10-12-2026): máy chủ chỉ cho Admin đọc lẫn sửa
 * (``require_admin`` ở cả GET lẫn PATCH). Trang quyết theo PHẢN HỒI máy chủ, không theo vai ở giao diện: GET trả 403
 * ``PERMISSION_DENIED`` ⇒ câu "Trang này chỉ dành cho Quản trị viên." — nhánh này đặt TRƯỚC cả bảng lẫn hộp Sửa, nên dữ
 * liệu cũ React Query còn giữ sau một lần tải lại bị 403 cũng KHÔNG hiện. Lỗi khác (5xx, mạng…) ⇒ "Không tải được…".
 * Khoá nhạy cảm (bí mật, token) KHÔNG được lưu ở đây.
 */
"use client"

import { useState } from "react"
import { isAxiosError } from "axios"

import { PageContainer } from "@/components/layouts/PageContainer"
import { PageHeader } from "@/components/layouts/PageHeader"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Skeleton } from "@/components/ui/skeleton"
import { Pencil, Loader2 } from "lucide-react"

import {
  useSystemConfigList,
  useUpdateSystemConfig,
} from "@/hooks/admin/useSystemConfig"
import type { SystemConfigResponse } from "@/lib/zod/system-config"

function formatValueForDisplay(value: unknown): string {
  if (value === null || value === undefined) return "—"
  if (typeof value === "string") return value
  if (typeof value === "number" || typeof value === "boolean") return String(value)
  // Compact JSON for nested shapes — multi-line view lives in the edit
  // dialog, the table cell stays single-line readable.
  return JSON.stringify(value)
}

function formatValueForEdit(value: unknown): string {
  if (value === null || value === undefined) return "null"
  if (typeof value === "string") return value
  return JSON.stringify(value, null, 2)
}

/**
 * Parse the textarea content back into the JSON shape the BE expects.
 *
 * BE stores heterogeneous JSONB so we accept:
 *   - Bare strings (single line, no JSON wrapping)
 *   - Numbers, booleans, null
 *   - Arrays / nested objects (valid JSON)
 *
 * Order matters: try strict JSON first so ``"5"`` round-trips as a
 * string and ``5`` parses as int. If JSON.parse fails the input is
 * treated as a raw string.
 */
function parseEditedValue(raw: string): unknown {
  const trimmed = raw.trim()
  if (trimmed === "") return ""
  try {
    return JSON.parse(trimmed)
  } catch {
    return trimmed
  }
}

/**
 * Máy chủ từ chối vì người gọi KHÔNG phải Admin: 403 + ``error_code = PERMISSION_DENIED`` (thân của ``require_admin``).
 * 403 "phải đổi mật khẩu" mang ``error_code = HTTP_403`` + ``detail.code`` nên KHÔNG khớp — luồng ấy do interceptor
 * (``lib/api/client.ts``) tự đưa người dùng tới form đổi mật khẩu; trang không chen vào.
 */
function isAdminOnlyDenial(error: unknown): boolean {
  if (!isAxiosError(error)) return false
  const response = error.response
  if (!response || response.status !== 403) return false
  const body = response.data as { error_code?: unknown } | null | undefined
  return body?.error_code === "PERMISSION_DENIED"
}

export default function SystemConfigPage() {
  const { data, isLoading, isError, error } = useSystemConfigList()
  const updateMutation = useUpdateSystemConfig()

  const [editTarget, setEditTarget] = useState<SystemConfigResponse | null>(null)
  const [valueDraft, setValueDraft] = useState("")
  const [descriptionDraft, setDescriptionDraft] = useState("")

  const openEdit = (row: SystemConfigResponse) => {
    setEditTarget(row)
    setValueDraft(formatValueForEdit(row.value))
    setDescriptionDraft(row.description ?? "")
  }

  const closeEdit = () => {
    setEditTarget(null)
    setValueDraft("")
    setDescriptionDraft("")
  }

  const handleSubmit = async () => {
    if (!editTarget) return
    await updateMutation.mutateAsync({
      key: editTarget.key,
      data: {
        value: parseEditedValue(valueDraft),
        description: descriptionDraft.trim() === "" ? null : descriptionDraft,
      },
    })
    closeEdit()
  }

  const rows = data?.items ?? []

  const header = (
    <PageHeader
      title="Cấu hình hệ thống"
      description="Chỉnh sửa các tham số runtime của hệ thống (max nguyện vọng / năm tuyển sinh mặc định / cờ tính năng). Giá trị nhận JSON hợp lệ (số, chuỗi, mảng) hoặc text thuần."
    />
  )

  // Nhánh 403 ĐẶT TRƯỚC cả bảng lẫn hộp Sửa (kế hoạch bản 2 V4): sau một lần tải lại bị 403, React Query vẫn giữ ``data``
  // cũ và hộp Sửa giữ bản nháp riêng — trả sớm ở đây thì không cái nào được vẽ.
  if (isError && isAdminOnlyDenial(error) && rows.length === 0) {
    return (
      <PageContainer>
        {header}
        <Card>
          <CardContent className="pt-6">
            <p
              role="alert"
              className="text-sm text-muted-foreground"
              data-testid="system-config-admin-only"
            >
              Trang này chỉ dành cho Quản trị viên.
            </p>
          </CardContent>
        </Card>
      </PageContainer>
    )
  }

  return (
    <PageContainer>
      {header}

      <Card>
        <CardHeader>
          <CardTitle>Các tham số runtime</CardTitle>
          <CardDescription>
            Sau khi sửa, giá trị có hiệu lực ngay với mọi request tiếp theo —
            không cần restart backend. Phím nhạy cảm (secret, token) tuyệt
            đối không được lưu ở đây.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {isError ? (
            <p
              role="alert"
              className="text-sm text-destructive"
              data-testid="system-config-load-error"
            >
              Không tải được tham số hệ thống. Vui lòng thử lại.
            </p>
          ) : isLoading ? (
            <div className="space-y-2" data-testid="system-config-loading">
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
            </div>
          ) : rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              Chưa có tham số nào được khởi tạo.
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Key</TableHead>
                  <TableHead>Giá trị</TableHead>
                  <TableHead>Mô tả</TableHead>
                  <TableHead>Cập nhật gần nhất</TableHead>
                  <TableHead className="text-right">Thao tác</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.key} data-testid={`system-config-row-${row.key}`}>
                    <TableCell className="font-mono text-xs">{row.key}</TableCell>
                    <TableCell className="max-w-xs truncate font-mono text-xs">
                      {formatValueForDisplay(row.value)}
                    </TableCell>
                    <TableCell className="max-w-md text-xs text-muted-foreground">
                      {row.description ?? "—"}
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      {new Date(row.updated_at).toLocaleString("vi-VN")}
                    </TableCell>
                    <TableCell className="text-right">
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => openEdit(row)}
                        data-testid={`system-config-edit-${row.key}`}
                      >
                        <Pencil className="mr-1 h-3.5 w-3.5" />
                        Sửa
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Dialog open={editTarget !== null} onOpenChange={(o) => !o && closeEdit()}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>
              Sửa cấu hình: <code>{editTarget?.key}</code>
            </DialogTitle>
            <DialogDescription>
              Giá trị mới được áp dụng ngay. Nhập JSON hợp lệ (số / chuỗi
              JSON / mảng / object) hoặc plain string. Mọi thay đổi đều ghi
              audit log.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4">
            <div className="space-y-2">
              <label
                htmlFor="system-config-value"
                className="text-sm font-medium"
              >
                Giá trị
              </label>
              <Textarea
                id="system-config-value"
                value={valueDraft}
                onChange={(e) => setValueDraft(e.target.value)}
                rows={6}
                className="font-mono text-xs"
                data-testid="system-config-value-input"
              />
              <p className="text-xs text-muted-foreground">
                Hệ thống thử parse JSON trước; nếu không phải JSON hợp lệ sẽ
                lưu nguyên dạng chuỗi.
              </p>
            </div>

            <div className="space-y-2">
              <label
                htmlFor="system-config-description"
                className="text-sm font-medium"
              >
                Mô tả (tuỳ chọn)
              </label>
              <Input
                id="system-config-description"
                value={descriptionDraft}
                onChange={(e) => setDescriptionDraft(e.target.value)}
                placeholder="Mô tả khoá cấu hình, ghi chú quyết định..."
              />
            </div>
          </div>

          <DialogFooter>
            <Button variant="outline" onClick={closeEdit}>
              Huỷ
            </Button>
            <Button
              onClick={handleSubmit}
              disabled={updateMutation.isPending}
              data-testid="system-config-submit"
            >
              {updateMutation.isPending && (
                <Loader2 className="mr-1 h-4 w-4 animate-spin" />
              )}
              Lưu
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </PageContainer>
  )
}
