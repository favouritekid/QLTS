/**
 * GĐ2-B — React Query cho lần xét nháp (E1–E9).
 *
 * ĐÍNH CHÍNH 2 §1 (DC-1, CHẶN): mọi query mang `config_changed_since_run` — E2 (danh sách), E3 (chi tiết), E7 (danh sách
 * lượt), E8 (chi tiết lượt) — dùng `staleTime: 0` + `gcTime: 0`: cờ ấy máy chủ tính LÚC GET (HĐ4 §3.3), giữ bản cũ là giấu băng
 * "Cấu hình đã đổi" (cấu hình có thể đổi KHÔNG qua thao tác ghi của màn này — vd sửa bảng chỉ tiêu ở thẻ khác). `gcTime: 0` ⇒ rời
 * màn là bản ghi bị gỡ khỏi bộ đệm; quay lại thì hiện "đang tải", KHÔNG vẽ bản cũ trong lúc chờ. E8 KHÔNG `placeholderData`. Tải
 * lỗi (kể cả 429) thì màn hiện LỖI, không vẽ dữ liệu cũ (thành phần đọc `isError` TRƯỚC `data`). Khuôn:
 * `hooks/admin/useCouncilDocuments.ts:319-336`.
 *
 * Thiết kế §6.1 + đính chính 1 / 2 §1: SAU MỌI thao tác ghi (E1, E4, E5, E6, và ghi lựa chọn C2 — `use-review-selections.ts`
 * gọi CÙNG `refreshAfterReviewWrite`) — khi thao tác KẾT THÚC, BẤT KỂ kết quả (thành công,
 * 409, 502 / 504 chưa rõ) — làm mới E2 + E3 + E7 + E8 (`onSettled`, không `onSuccess`). Đợt F2: thêm E10 (`floor-candidates`
 * mang `session_version` / `available_actions` / mức sàn ĐANG lưu) vào CÙNG hàm làm mới và CÙNG khuôn DC-1.
 *
 * Không tự tải lại khi quay lại cửa sổ (R6 — giới hạn `ADMIN_READ` theo IP); không tự thử lại (người dùng bấm "Tải lại").
 */
import { useMutation, useMutationState, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query"

import {
  addReviewMembers,
  cancelReviewSession,
  createReviewRun,
  createReviewSession,
  getReviewFloorCandidates,
  getReviewMember,
  getReviewReasonCatalog,
  getReviewRun,
  getReviewSession,
  listReviewMembers,
  listReviewRounds,
  listReviewRunRows,
  listReviewRuns,
  listReviewSessions,
  putReviewFloors,
  putReviewOldDecision,
  removeReviewMember,
  type ReviewMemberListParams,
  type ReviewPageParams,
  type ReviewRowParams,
  type ReviewSessionListParams,
} from "@/lib/api/review-sessions"
import type { DraftId } from "@/lib/review-sessions/draft-id"
import { NotSentError, RECHECK_FACT, RECHECK_FAILED, RESELECT_FACT, RESELECT_UNSEEN } from "@/lib/review-sessions/member-messages"
import { describeReviewSessionError, isAccessLost } from "@/lib/review-sessions/messages"
import type {
  ReviewFloorsPutBody,
  ReviewMemberAddBody,
  ReviewMemberRemoveBody,
  ReviewOldDecisionBody,
  ReviewRunCreateBody,
  ReviewSessionCancelBody,
  ReviewSessionCreateBody,
} from "@/lib/zod/review-sessions"

export const reviewSessionKeys = {
  all: ["review-sessions"] as const,
  /** E2 — mọi trang / bộ lọc */
  lists: () => [...reviewSessionKeys.all, "list"] as const,
  list: (params: ReviewSessionListParams) => [...reviewSessionKeys.lists(), params] as const,
  session: (sessionId: number) => [...reviewSessionKeys.all, "session", sessionId] as const,
  /** E3 */
  detail: (sessionId: number) => [...reviewSessionKeys.session(sessionId), "detail"] as const,
  /** E7 — mọi trang */
  runLists: (sessionId: number) => [...reviewSessionKeys.session(sessionId), "runs"] as const,
  runList: (sessionId: number, params: ReviewPageParams) => [...reviewSessionKeys.runLists(sessionId), params] as const,
  /** E8 — mọi lượt của lần xét */
  runDetails: (sessionId: number) => [...reviewSessionKeys.session(sessionId), "run"] as const,
  runDetail: (sessionId: number, runId: number) => [...reviewSessionKeys.runDetails(sessionId), runId] as const,
  /** E9 */
  rows: (sessionId: number, runId: number, params: ReviewRowParams) =>
    [...reviewSessionKeys.session(sessionId), "rows", runId, params] as const,
  /** E10 — học vụ cho màn nhập điểm sàn */
  floorCandidates: (sessionId: number) => [...reviewSessionKeys.session(sessionId), "floor-candidates"] as const,
  /** M1 — mọi trang / bộ lọc */
  memberLists: (sessionId: number) => [...reviewSessionKeys.session(sessionId), "members"] as const,
  memberList: (sessionId: number, params: ReviewMemberListParams) =>
    [...reviewSessionKeys.memberLists(sessionId), params] as const,
  /** M2 — mọi em */
  memberDetails: (sessionId: number) => [...reviewSessionKeys.session(sessionId), "member"] as const,
  memberDetail: (sessionId: number, memberId: number) => [...reviewSessionKeys.memberDetails(sessionId), memberId] as const,
  /** S2 — bảng tổng, số em trên Quyết định cũ (`use-review-outcome.ts`) */
  outcome: (sessionId: number) => [...reviewSessionKeys.session(sessionId), "outcome"] as const,
  caps: (sessionId: number) => [...reviewSessionKeys.session(sessionId), "caps"] as const,
  /** đợt tuyển sinh của một năm (hộp "Tạo lần xét") */
  roundLists: () => [...reviewSessionKeys.all, "rounds"] as const,
  rounds: (academicYear: number) => [...reviewSessionKeys.roundLists(), academicYear] as const,
}

/**
 * DC-1 — tuỳ chọn CHUNG cho E2 / E3 / E7 / E8 (MỘT chỗ; test mức hook khoá từng query). Không `placeholderData` ở đây: đổi khoá
 * (trang, bộ lọc, lượt khác) ⇒ "đang tải", không mượn dữ liệu của khoá khác.
 */
export const FRESH_ONLY_QUERY_OPTIONS = {
  staleTime: 0,
  gcTime: 0,
  retry: false,
  refetchOnWindowFocus: false,
} as const

/** Khoá CHUNG của mọi thao tác ghi trên MỘT lần xét: màn đếm "đang gửi" theo khoá này, không đếm thao tác của màn khác. */
export const reviewWriteKey = (sessionId: number) => ["review-session-write", sessionId] as const

// ═══════════════════════════════════════ đọc ═══════════════════════════════════════
/** E2 */
export function useReviewSessionList(params: ReviewSessionListParams, enabled = true) {
  return useQuery({
    queryKey: reviewSessionKeys.list(params),
    queryFn: ({ signal }) => listReviewSessions(params, signal),
    enabled,
    ...FRESH_ONLY_QUERY_OPTIONS,
  })
}

/** E3 */
export function useReviewSession(sessionId: number, enabled = true) {
  return useQuery({
    queryKey: reviewSessionKeys.detail(sessionId),
    queryFn: ({ signal }) => getReviewSession(sessionId, signal),
    enabled,
    ...FRESH_ONLY_QUERY_OPTIONS,
  })
}

/** E7 */
export function useReviewRuns(sessionId: number, params: ReviewPageParams, enabled = true) {
  return useQuery({
    queryKey: reviewSessionKeys.runList(sessionId, params),
    queryFn: ({ signal }) => listReviewRuns(sessionId, params, signal),
    enabled,
    ...FRESH_ONLY_QUERY_OPTIONS,
  })
}

/** E8 — KHÔNG `placeholderData` (đính chính 2 §1). */
export function useReviewRun(sessionId: number, runId: number, enabled = true) {
  return useQuery({
    queryKey: reviewSessionKeys.runDetail(sessionId, runId),
    queryFn: ({ signal }) => getReviewRun(sessionId, runId, signal),
    enabled,
    ...FRESH_ONLY_QUERY_OPTIONS,
  })
}

/**
 * E10 — học vụ của năm lần xét cho màn soạn điểm sàn (phụ lục HĐ4 E10). Mang `session_version`, `available_actions` và mức sàn ĐANG
 * lưu (một ảnh chụp) ⇒ CÙNG khuôn DC-1 với E2 / E3 / E7 / E8: `staleTime 0`, `gcTime 0`, không `placeholderData`; tải lỗi ⇒ màn
 * hiện LỖI, không vẽ dữ liệu cũ. Chỉ gọi khi đang soạn (`enabled`) — chế độ xem đọc `floors` của E3 (bớt một lần gọi `ADMIN_READ`).
 */
export function useReviewFloorCandidates(sessionId: number, enabled = true) {
  return useQuery({
    queryKey: reviewSessionKeys.floorCandidates(sessionId),
    queryFn: ({ signal }) => getReviewFloorCandidates(sessionId, signal),
    enabled,
    ...FRESH_ONLY_QUERY_OPTIONS,
  })
}

/**
 * F4 — giữ dòng của trang trước làm chỗ tạm CHỈ khi lật trang trong CÙNG lần xét / lượt / tab / bộ lọc / cỡ trang. Đổi tab hay bộ lọc
 * ⇒ "đang tải", KHÔNG vẽ dòng của tab / bộ lọc khác dưới tiêu đề mới.
 */
export function isSameRowsQueryOtherPage(
  previousKey: readonly unknown[] | undefined,
  sessionId: number,
  runId: number,
  params: ReviewRowParams,
): boolean {
  if (previousKey === undefined) return false
  const prev = reviewSessionKeys.rows(sessionId, runId, params)
  if (previousKey.length !== prev.length) return false
  for (let i = 0; i < prev.length - 1; i += 1) if (previousKey[i] !== prev[i]) return false
  const p = previousKey[prev.length - 1] as ReviewRowParams | undefined
  if (p === undefined || p === null || typeof p !== "object") return false
  return (
    p.tab === params.tab &&
    p.offering_academic_info_id === params.offering_academic_info_id &&
    p.reason_code === params.reason_code &&
    p.flag === params.flag &&
    p.page_size === params.page_size
  )
}

/**
 * E9 — dòng của lượt kiểm. KHÔNG mang `config_changed_since_run` (băng ấy đọc từ E8). Dòng của lượt đã xong là bất biến trừ
 * họ tên / đơn vị (HĐ4 §7) ⇒ `staleTime` 2 phút (bớt lần gọi `ADMIN_READ` khi quay lại trang đã xem — R6). F4 chốt: giữ trang cũ
 * làm chỗ tạm CHỈ khi lật trang (`isSameRowsQueryOtherPage`); đổi tab / bộ lọc ⇒ "đang tải". Tải lỗi (kể cả 429) ⇒ màn đọc
 * `isError` TRƯỚC `data`, không vẽ dòng cũ.
 */
export function useReviewRunRows(sessionId: number, runId: number, params: ReviewRowParams, enabled = true) {
  return useQuery({
    queryKey: reviewSessionKeys.rows(sessionId, runId, params),
    queryFn: ({ signal }) => listReviewRunRows(sessionId, runId, params, signal),
    enabled,
    staleTime: 2 * 60 * 1000,
    retry: false,
    refetchOnWindowFocus: false,
    placeholderData: (previousData, previousQuery) =>
      isSameRowsQueryOtherPage(previousQuery?.queryKey, sessionId, runId, params) ? previousData : undefined,
  })
}

/** Khoá của danh mục câu lý do — NGOÀI `reviewSessionKeys.all` (không bị làm mới theo thao tác ghi của lần xét: danh mục tĩnh). */
export const REVIEW_REASON_CATALOG_KEY = ["review-reasons"] as const

/**
 * Danh mục câu lý do của máy chủ (R2 nhóm 1 — một nguồn). Danh mục tĩnh theo phiên bản máy chủ ⇒ giữ 30 phút, không tự thử lại, không
 * tự tải lại khi quay lại cửa sổ (R6 — `ADMIN_READ`). Đang tải / 403 / lỗi ⇒ `data` rỗng ⇒ `reasonLabel` rơi về bảng câu sẵn có của
 * giao diện rồi câu chung có mã — màn KHÔNG chờ, KHÔNG hỏng.
 */
export function useReviewReasonCatalog() {
  return useQuery({
    queryKey: REVIEW_REASON_CATALOG_KEY,
    queryFn: ({ signal }) => getReviewReasonCatalog(signal),
    staleTime: 30 * 60 * 1000,
    retry: false,
    refetchOnWindowFocus: false,
  })
}

/** Đợt tuyển sinh của một năm (hộp "Tạo lần xét"). `academicYear === null` ⇒ không gọi. */
export function useReviewRounds(academicYear: number | null) {
  return useQuery({
    queryKey: reviewSessionKeys.rounds(academicYear ?? 0),
    queryFn: () => {
      if (academicYear === null) throw new Error("Chưa chọn năm.")
      return listReviewRounds(academicYear)
    },
    enabled: academicYear !== null,
    staleTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  })
}

/** M1 (S1) — CÙNG khuôn DC-1: không giữ bản cũ, không mượn dòng của bộ lọc khác. */
export function useReviewMembers(sessionId: number, params: ReviewMemberListParams, enabled = true) {
  return useQuery({
    queryKey: reviewSessionKeys.memberList(sessionId, params),
    queryFn: ({ signal }) => listReviewMembers(sessionId, params, signal),
    enabled,
    ...FRESH_ONLY_QUERY_OPTIONS,
  })
}

/** M2 (S1) — `memberId === null` ⇒ không gọi. */
export function useReviewMember(sessionId: number, memberId: number | null) {
  return useQuery({
    queryKey: reviewSessionKeys.memberDetail(sessionId, memberId ?? 0),
    queryFn: ({ signal }) => {
      if (memberId === null) throw new Error("Chưa chọn hồ sơ.")
      return getReviewMember(sessionId, memberId, signal)
    },
    enabled: memberId !== null,
    ...FRESH_ONLY_QUERY_OPTIONS,
  })
}

// ═══════════════════════════════════════ ghi ═══════════════════════════════════════
/** Lệnh ghi của một bản soạn. */
export interface DraftWrite<B> {
  draftId: number
  body: B
}

/**
 * Khai ở `useMutation` chứ không ở `mutate()`: ô gửi bị tháo giữa chừng thì lời gọi lại vẫn chạy. Vì vậy lời gọi lại nhận mã của bản soạn đã
 * GỬI, không tin bản soạn đang mở.
 */
export interface DraftWriteHandlers {
  onSuccess: (draftId: number) => void
  onError: (error: unknown, draftId: number) => void
}

/**
 * Mã bản soạn của các lệnh ghi ĐANG GỬI cho lần xét (lệnh không thuộc bản soạn nào, như chạy kiểm ⇒ `undefined`). Đọc từ bộ nhớ chung của
 * React Query nên còn đúng sau khi màn bị tháo rồi dựng lại, lúc `isPending` của hook mới dựng đã về `false`.
 *  - còn lệnh bất kỳ ⇒ khoá nút ghi và nút mở bản soạn mới;
 *  - lệnh của chính bản soạn ⇒ khoá thêm ô gõ và nút bỏ. Lượt kiểm hồ sơ có thể lâu, không được chặn người đang gõ.
 */
export function useReviewWritesPending(sessionId: number): readonly (DraftId | undefined)[] {
  return useMutationState({
    filters: { mutationKey: reviewWriteKey(sessionId), status: "pending" },
    select: (mutation) => (mutation.state.variables as { draftId?: DraftId } | undefined)?.draftId,
  })
}

/**
 * Làm mới sau MỘT thao tác ghi — gọi ở `onSettled` (bất kể kết quả). Không chờ: refetch treo không được giữ nút ở trạng thái
 * "đang gửi" (màn khoá nút ghi trong lúc E3 đang tải lại để thao tác kế dùng `version` mới nhất).
 */
export function refreshAfterReviewWrite(queryClient: QueryClient, sessionId: number | null): void {
  void queryClient.invalidateQueries({ queryKey: reviewSessionKeys.lists() })
  if (sessionId === null) return
  void queryClient.invalidateQueries({ queryKey: reviewSessionKeys.detail(sessionId) })
  void queryClient.invalidateQueries({ queryKey: reviewSessionKeys.runLists(sessionId) })
  void queryClient.invalidateQueries({ queryKey: reviewSessionKeys.runDetails(sessionId) })
  void queryClient.invalidateQueries({ queryKey: reviewSessionKeys.floorCandidates(sessionId) })
  // S1 — M1. M2 (chi tiết một em) KHÔNG làm mới ở đây: bỏ em xong cũng gọi hàm này, mà tải lại đúng em vừa bỏ chỉ ra 404. Thao tác đổi kết
  // quả của em mà em vẫn còn ⇒ `refreshAfterResultChange`. `gcTime 0` ⇒ mở lại khung là tải mới.
  void queryClient.invalidateQueries({ queryKey: reviewSessionKeys.memberLists(sessionId) })
  // S2 — số chỗ, số em và điều còn vướng đổi theo MỌI thao tác ghi của lần xét.
  void queryClient.invalidateQueries({ queryKey: reviewSessionKeys.outcome(sessionId) })
  void queryClient.invalidateQueries({ queryKey: reviewSessionKeys.caps(sessionId) })
}

/** Kết quả của em có thể vừa đổi (ghi hoặc bỏ lựa chọn, điều chỉnh; lượt kiểm vừa xong): như trên, thêm chi tiết em đang mở. */
export function refreshAfterResultChange(queryClient: QueryClient, sessionId: number): void {
  refreshAfterReviewWrite(queryClient, sessionId)
  void queryClient.invalidateQueries({ queryKey: reviewSessionKeys.memberDetails(sessionId) })
}

/** Nút "Tải lại" của trang lần xét: mọi thẻ đang hiện, không riêng E3. */
export function useReloadReviewSession(sessionId: number): () => void {
  const queryClient = useQueryClient()
  return () => void queryClient.invalidateQueries({ queryKey: reviewSessionKeys.session(sessionId) })
}

/** E1. Đợt có thể vừa đổi (400 `review_round_invalid`) ⇒ làm mới cả danh sách đợt. */
export function useCreateReviewSession() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ReviewSessionCreateBody) => createReviewSession(body),
    retry: false,
    gcTime: 0,
    onSettled: () => {
      refreshAfterReviewWrite(queryClient, null)
      void queryClient.invalidateQueries({ queryKey: reviewSessionKeys.roundLists() })
    },
  })
}

/** E4. Lời gọi lại khi lỗi nhận cả thân đã gửi: máy chủ chỉ ra dòng sai theo vị trí trong thân ấy. */
export function usePutReviewFloors(
  sessionId: number,
  handlers?: Pick<DraftWriteHandlers, "onSuccess"> & { onError: (error: unknown, sent: DraftWrite<ReviewFloorsPutBody>) => void },
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ body }: DraftWrite<ReviewFloorsPutBody>) => putReviewFloors(sessionId, body),
    retry: false,
    gcTime: 0,
    onSuccess: (_, sent) => handlers?.onSuccess(sent.draftId),
    onError: (error, sent) => handlers?.onError(error, sent),
    onSettled: () => refreshAfterReviewWrite(queryClient, sessionId),
  })
}

/** E5. `gcTime: 0` ⇒ lý do huỷ không nằm lại trong MutationCache. */
export function useCancelReviewSession(sessionId: number, handlers?: DraftWriteHandlers) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ body }: DraftWrite<ReviewSessionCancelBody>) => cancelReviewSession(sessionId, body),
    retry: false,
    gcTime: 0,
    onSuccess: (_, sent) => handlers?.onSuccess(sent.draftId),
    onError: (error, sent) => handlers?.onError(error, sent.draftId),
    onSettled: () => refreshAfterReviewWrite(queryClient, sessionId),
  })
}

/** E6 */
export function useCreateReviewRun(sessionId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: (body: ReviewRunCreateBody) => createReviewRun(sessionId, body),
    retry: false,
    gcTime: 0,
    onSettled: () => refreshAfterResultChange(queryClient, sessionId),
  })
}

/**
 * Thêm hoặc bỏ em ở lần xét đã có lựa chọn thì Ban thư ký phải chọn lại cả lần xét, nên người bấm phải thấy câu báo trước. Ghi lựa chọn không
 * tăng `version` ⇒ máy chủ không từ chối thay được: màn chưa hiện câu báo thì đọc lại cờ ngay trước khi ghi, vừa có lựa chọn thì chưa gửi.
 */
async function assertReselectNoticeSeen(sessionId: number, noticeShown: boolean): Promise<void> {
  if (noticeShown) return
  const session = await getReviewSession(sessionId).catch((error: unknown) => {
    // Mất quyền xem thì chỗ gọi phải biết để dọn bản đang soạn; bấm lần nữa cũng vậy.
    if (isAccessLost(describeReviewSessionError(error))) throw error
    throw new NotSentError(RECHECK_FAILED, RECHECK_FACT)
  })
  if (session.has_selections) throw new NotSentError(RESELECT_UNSEEN, RESELECT_FACT)
}

/** M5 (S1). Biến của mutation chỉ là id hồ sơ + `version` — số CCCD không đi qua đây. `noticeShown`: câu báo phải chọn lại đang hiện. */
export function useAddReviewMembers(sessionId: number, handlers?: DraftWriteHandlers) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: async ({ body, noticeShown }: DraftWrite<ReviewMemberAddBody> & { noticeShown: boolean }) => {
      await assertReselectNoticeSeen(sessionId, noticeShown)
      return addReviewMembers(sessionId, body)
    },
    retry: false,
    gcTime: 0,
    onSuccess: (_, sent) => handlers?.onSuccess(sent.draftId),
    onError: (error, sent) => handlers?.onError(error, sent.draftId),
    onSettled: () => refreshAfterReviewWrite(queryClient, sessionId),
  })
}

export interface MemberRemoval {
  /** chỗ soạn ở khung của em (`memberSlotId`) */
  draftId: DraftId
  memberId: number
  body: ReviewMemberRemoveBody
  noticeShown: boolean
}

/** M6 (S1). `gcTime: 0` ⇒ lý do bỏ em không nằm lại trong MutationCache. */
export function useRemoveReviewMember(
  sessionId: number,
  handlers?: { onSuccess: (memberId: number) => void; onError: (error: unknown, memberId: number) => void },
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: async ({ memberId, body, noticeShown }: MemberRemoval) => {
      await assertReselectNoticeSeen(sessionId, noticeShown)
      return removeReviewMember(sessionId, memberId, body)
    },
    retry: false,
    gcTime: 0,
    onSuccess: (_, sent) => handlers?.onSuccess(sent.memberId),
    onError: (error, sent) => handlers?.onError(error, sent.memberId),
    // Bỏ hỏng ⇒ khung của em còn mở, người bấm phải xem lại trên số liệu mới.
    onSettled: (_, error) =>
      error === null ? refreshAfterReviewWrite(queryClient, sessionId) : refreshAfterResultChange(queryClient, sessionId),
  })
}

/** M7 (S1). */
export function useSetReviewOldDecision(sessionId: number, handlers?: DraftWriteHandlers) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ body }: DraftWrite<ReviewOldDecisionBody>) => putReviewOldDecision(sessionId, body),
    retry: false,
    gcTime: 0,
    onSuccess: (_, sent) => handlers?.onSuccess(sent.draftId),
    onError: (error, sent) => handlers?.onError(error, sent.draftId),
    onSettled: () => refreshAfterReviewWrite(queryClient, sessionId),
  })
}
