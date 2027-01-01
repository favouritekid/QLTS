/**
 * Văn bản Hội đồng — định dạng HIỂN THỊ (không quyết định nghiệp vụ gì).
 */
import { VERIFIED_FORMAT_INVALID, VERIFIED_FORMAT_INVALID_MESSAGE } from "@/lib/document-review/messages"
import { getStatusConfig } from "@/lib/status-config"

/** Nhãn trạng thái hồ sơ (chỉ để đọc) + mã gốc của máy chủ — mức chặn / cảnh báo do MÁY CHỦ quyết. */
export function statusLabel(s: string): string {
  const labelText = getStatusConfig(s).label
  return labelText && labelText !== s ? `${labelText} (${s})` : s
}

/** Nhãn loại mẫu — trùng `TEN_LOAI` của `council_document_template_service.py`. Loại lạ ⇒ in nguyên. */
const TEMPLATE_KIND_LABELS: Record<string, string> = {
  bien_ban: "Biên bản",
  quyet_dinh: "Quyết định",
  danh_sach: "Danh sách xét tuyển",
}

export function templateKindLabel(kind: string): string {
  return TEMPLATE_KIND_LABELS[kind] ?? kind
}

/** sha256 rút gọn để nhìn (12 ký tự đầu) — bản đầy đủ ở thuộc tính `title`. */
export function shortSha(sha: string): string {
  return sha.length > 12 ? `${sha.slice(0, 12)}…` : sha
}

export function formatSize(byte: number): string {
  if (byte < 1024) return `${byte} B`
  if (byte < 1024 * 1024) return `${(byte / 1024).toFixed(1)} KB`
  return `${(byte / (1024 * 1024)).toFixed(2)} MB`
}

/** Thời điểm ISO (UTC) ⇒ giờ Việt Nam, dạng dd/MM/yyyy HH:mm. Không đọc được ⇒ in nguyên. */
export function formatTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return new Intl.DateTimeFormat("vi-VN", {
    timeZone: "Asia/Ho_Chi_Minh",
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(d)
}

/** Ngày YYYY-MM-DD ⇒ dd/MM/yyyy (không qua múi giờ). */
export function formatDate(iso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso)
  return m ? `${m[3]}/${m[2]}/${m[1]}` : iso
}

export function userIdLabel(id: number | null): string {
  return id === null ? "—" : `Tài khoản #${id}`
}

/** Tên người máy chủ trả (`nguoi_tao_ten` / `nguoi_tai_ten` / `nguoi_xoa_ten`: họ tên, không có thì tên đăng nhập); `null` (tài khoản không còn) ⇒ "Tài khoản #n". */
export function userLabel(name: string | null | undefined, id: number | null): string {
  return name ? name : userIdLabel(id)
}

// ── mức kiểm trước (bước 1–2) ────────────────────────────────────────────────
const CHECK_ITEM_LABELS: Record<string, string> = {
  duoc_dung: "Được dựng",
  can_xac_nhan: "Cần xác nhận",
  bi_chan: "Bị chặn",
}
/** Nhãn mức do MÁY CHỦ quyết; mã lạ ⇒ in nguyên (không suy mức). */
export function checkItemLabel(item: string): string {
  return CHECK_ITEM_LABELS[item] ?? item
}

/**
 * Câu lý do của cổng — hiện NGUYÊN VĂN `cau` của máy chủ. Riêng mã lỗi dữ liệu MỚI của GĐ1b (luật in v1.2,
 * `verified_format_invalid`) khi máy chủ chưa có câu (`cau` rỗng hoặc chính là mã — `ROW_DATA_ERROR_REASONS.get(m, m)`)
 * ⇒ câu tiếng Việt, không để người dùng đọc mã tiếng Anh.
 */
export function checkReasonText(reason: { ma: string; cau: string }): string {
  const cau = reason.cau.trim()
  if (reason.ma === VERIFIED_FORMAT_INVALID && (cau === "" || cau === reason.ma)) return VERIFIED_FORMAT_INVALID_MESSAGE
  return reason.cau
}

// ── tình trạng bộ / văn bản (danh sách bộ, bước 6) ───────────────────────────
const SET_STATE_LABELS: Record<string, string> = {
  chua_ghi_nhan: "Chưa ghi nhận",
  con_hieu_luc: "Còn hiệu lực",
  het_hieu_luc: "Hết hiệu lực",
  da_huy_ghi_nhan: "Đã huỷ ghi nhận",
  chua_xac_dinh: "Chưa xác định",
}
export function setStateLabel(t: string): string {
  return SET_STATE_LABELS[t] ?? t
}
/** Chú thích đi kèm nhãn "Chưa ghi nhận" (đặc tả 3.4): nói đúng nghĩa của nhãn. */
export const NOT_RECORDED_NOTE = "phần mềm chưa có bản ghi Quyết định đã ký của bộ này; không có nghĩa là giấy chưa ký"

const DECISION_KIND_LABELS: Record<string, string> = {
  trung_tuyen: "Quyết định trúng tuyển",
  bo_sung: "Quyết định bổ sung",
}
export function decisionKindLabel(kind: string): string {
  return DECISION_KIND_LABELS[kind] ?? kind
}

const DECISION_STATUS_LABELS: Record<string, string> = {
  hieu_luc: "Còn hiệu lực",
  het_hieu_luc: "Hết hiệu lực",
  huy_ghi_nhan: "Đã huỷ ghi nhận",
}
export function decisionStatusLabel(t: string): string {
  return DECISION_STATUS_LABELS[t] ?? t
}

/** Vì sao một dòng của bộ không ghi nhận được (`dong_bi_chan` của 409 — mã của máy chủ, không kèm câu). Mã lạ ⇒ in nguyên. */
const BLOCKED_ROW_REASON_LABELS: Record<string, string> = {
  da_co_quyet_dinh: "đã có tên trong một Quyết định đang hiệu lực",
  cho_admin_quyet: "thuộc Quyết định đã bị huỷ hiệu lực, chờ Admin cho phép xét lại",
  dau_trung_tuyen_appsheet: "có dấu trúng tuyển từ hệ AppSheet",
  reserved_in_other_session: "đang giữ chỗ ở một lần xét đã khoá",
  chua_bo_dong_cu: "đang có dòng ở Quyết định gốc mà dòng ấy chưa nằm trong danh sách bỏ",
}
export function blockedRowReasonLabel(code: string): string {
  return BLOCKED_ROW_REASON_LABELS[code] ?? code
}

/** Lý do một dòng dán mã không khớp (`POST /sets/doi-ma`) — máy chủ chỉ nêu SỐ DÒNG, không giá trị. */
const PASTE_CODE_REASON_LABELS: Record<string, string> = {
  rong: "dòng trống",
  trung: "mã trùng",
  ky_tu_la: "có ký tự lạ",
  sai_dinh_dang: "mã không đúng dạng (phải đúng 9 hoặc 12 chữ số)",
  // Hồ sơ ngoài phạm vi đơn vị của người gọi cũng báo `khong_khop` (máy chủ không phân biệt với "không có").
  khong_khop: "không khớp hồ sơ nào của năm học đã chọn (hoặc hồ sơ ngoài phạm vi của bạn)",
  nhieu_ho_so: "mã khớp nhiều hơn một hồ sơ",
}
export function pasteCodeReasonLabel(reason: string): string {
  return PASTE_CODE_REASON_LABELS[reason] ?? reason
}

/** Ngành trên hồ sơ để hiện: hồ sơ không có ngành (máy chủ trả chuỗi rỗng) ⇒ "—", như màn Hồ sơ tuyển sinh. */
export function majorLabel(major: string): string {
  return major.trim() === "" ? "—" : major
}

/** "Ngành · trình độ" của một dòng kiểm trước. */
export function majorWithLevel(major: string, level: string): string {
  const n = majorLabel(major)
  return level ? `${n} · ${level}` : n
}

/**
 * Nhãn tiếng Việt của TÊN TRƯỜNG ở bước 5 "Đối chiếu bản ký" (máy chủ trả khoá thô của dòng in — `CandidateRowV1`).
 * Bảng TRÌNH BÀY (không phải luật): chỉ khoá nghĩa chắc chắn; khoá khác ⇒ in nguyên khoá, không đoán nghĩa.
 */
const COMPARE_FIELD_LABELS: Record<string, string> = {
  ma_ho_so: "Mã hồ sơ",
  ho: "Họ",
  ten: "Tên",
  gioi_tinh: "Giới tính",
  ngay_sinh: "Ngày sinh",
  noi_sinh: "Nơi sinh",
  dan_toc: "Dân tộc",
  dia_chi: "Địa chỉ",
  van_hoa: "Văn hoá",
  nganh: "Ngành",
  ma_nganh: "Mã ngành",
  trinh_do: "Trình độ",
  to_hop: "Tổ hợp",
  phuong_thuc: "Phương thức",
  mon_to_hop: "Môn tổ hợp",
  diem_tb: "Điểm trung bình",
  tong_diem: "Tổng điểm",
  kv: "Khu vực",
  diem_kv: "Điểm khu vực",
  ut_ma: "Đối tượng ưu tiên",
  diem_ut: "Điểm ưu tiên",
}
export function compareFieldLabel(key: string): string {
  return COMPARE_FIELD_LABELS[key] ?? key
}
