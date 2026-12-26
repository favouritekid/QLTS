// src/lib/stores/consultation-draft.store.ts
/**
 * Kho ghi dở của form "Ghi nhận tư vấn" — CHỈ Ở BỘ NHỚ TRANG.
 *
 * Nội dung đang ghi, giờ sẽ lưu và trạng thái lưu nằm ở đây chứ không nằm trong form: form bị gỡ (chuyển lead) hoặc bị ẩn
 * (Next giữ trang cũ bằng `<Activity>`) thì lượt đang ghi vẫn còn. Form chỉ đọc / ghi ô của lead đang mở;
 * `ConsultationSaveRunner` là nơi duy nhất gửi lệnh lưu.
 *
 * ⚠️ KHÔNG `persist`, không storage: ghi chú là dữ liệu cá nhân của người học, không được nằm lại trên máy dùng chung.
 *
 * ⚠️ Tệp này nằm trên đường nhập của `lib/auth/clear-client-auth-state.ts` (tức của `lib/api/client.ts` và Server Component):
 * KHÔNG import `lib/auth/*`, `lib/socket/*`, `lib/api/*`, component hay hook React ở đây.
 */
import { create } from "zustand";

import { DEFAULT_CONSULTATION_METHOD } from "@/lib/constants/consultation-methods";
import type { ConsultationMethod } from "@/types/lead.types";

/** Thời gian chờ trước khi tự lưu, để cán bộ kịp đổi ý. */
export const CONSULTATION_COUNTDOWN_MS = 5000;

/** Mã lý do "Khác" — phải kèm chữ giải thích, và không tự đếm. */
export const OTHER_LOSS_REASON_CODE = "OTHER";

/** `keep`: giữ giờ hẹn đang có của lead. */
export type ScheduleOption = "none" | "30m" | "1h" | "tomorrow" | "custom" | "keep";

/** đang ghi · đang đếm (có `saveAt`) · đang lưu · lưu hỏng */
export type ConsultationDraftPhase = "editing" | "counting" | "saving" | "failed";

/** Vì sao lượt lưu hỏng. Nằm trong kho để form và thông báo nói CÙNG một điều. */
export interface SaveFailure {
  /**
   * Không biết máy chủ đã ghi hay chưa ⇒ không được khẳng định "chưa lưu", và phải xem lại trước khi gửi lần nữa. Chỉ nói về LẦN
   * GỬI này; ô có từng "chưa rõ" hay không thì hỏi `uncertainSince`.
   */
  uncertain: boolean;
  /** Câu cho người dùng đọc. */
  reason: string;
}

export interface DraftOutcome {
  id: string;
  name: string;
  isFinal: boolean;
  /** Hai cờ do form tính bằng `showsLossReason` / `requiresLossReason` lúc chọn — kho không tự suy luật. */
  asksLossReason: boolean;
  requiresLossReason: boolean;
}

/** Phần người dùng gõ / chọn, trừ kết quả và lý do (hai thứ ấy đổi là đổi lượt). */
export interface DraftFields {
  notes: string;
  method: ConsultationMethod;
  /** Giữ LỰA CHỌN, không giữ giờ: "30 phút nữa" tính từ lúc gửi. */
  scheduleOption: ScheduleOption;
  customDateTime: Date | undefined;
  /** Giờ hẹn đang có mà người dùng thấy lúc chọn `keep`, nguyên văn máy chủ gửi để máy chủ so được đúng cái hẹn ấy. */
  keptAppointment: string | null;
  lossReasonNote: string;
}

export interface ConsultationDraft extends DraftFields {
  key: string;
  userId: number;
  leadId: number;
  leadName: string | null;
  outcome: DraftOutcome | null;
  lossReasonCode: string | null;
  /** Mã lượt — đổi mỗi khi đổi kết quả / lý do hoặc gửi lại; việc đến muộn của lượt cũ so mã này rồi tự bỏ. */
  attemptId: number;
  phase: ConsultationDraftPhase;
  /** Mốc giờ (`Date.now()`) sẽ tự lưu; chỉ có khi `counting`. */
  saveAt: number | null;
  /** Chỉ có khi `failed`. */
  failure: SaveFailure | null;
  /**
   * Giờ (`Date.now()`) của lần gửi gần nhất mà không biết máy chủ đã ghi hay chưa; `null` là chưa từng. Bám theo Ô chứ không theo
   * lượt: đổi kết quả, lý do, ghi chú hay hoàn tác đều không làm lượt có thể đã nằm trên máy chủ biến mất, nên chỉ hết khi ô bị
   * xoá (lưu xong hoặc bỏ nội dung). Còn giờ này thì ô KHÔNG bao giờ tự đếm và tự gửi.
   */
  uncertainSince: number | null;
  /** Đổi mỗi khi ô đổi bất cứ gì — để lời xác nhận "bỏ" chỉ có hiệu lực với đúng nội dung người dùng đã thấy. */
  revision: number;
}

export interface DraftTarget {
  userId: number;
  leadId: number;
  leadName: string | null;
}

export type SaveTrigger = "timer" | "manual";
export type SaveBlocker = "no_outcome" | "missing_loss_reason" | "missing_loss_reason_note";

/** Ô chữ giải thích chỉ hiện với lý do "Khác"; ô không hiện thì chữ còn lại trong đó không thuộc lý do đang chọn. */
export function showsLossReasonNote(lossReasonCode: string | null): boolean {
  return lossReasonCode === OTHER_LOSS_REASON_CODE;
}

export const EMPTY_DRAFT_FIELDS: Readonly<DraftFields> = {
  notes: "",
  method: DEFAULT_CONSULTATION_METHOD,
  scheduleOption: "none",
  customDateTime: undefined,
  keptAppointment: null,
  lossReasonNote: "",
};

export function consultationDraftKey(userId: number, leadId: number): string {
  return `${userId}:${leadId}`;
}

/**
 * Phép kiểm DUY NHẤT "ô này gửi được chưa" về mặt nội dung. Form gọi để báo cho người dùng; `claimForSave` gọi lại nên không
 * đường gửi nào đi vòng được.
 */
export function findSaveBlocker(draft: ConsultationDraft): SaveBlocker | null {
  if (!draft.outcome) return "no_outcome";
  if (draft.outcome.requiresLossReason && !draft.lossReasonCode) return "missing_loss_reason";
  if (showsLossReasonNote(draft.lossReasonCode) && !draft.lossReasonNote.trim()) {
    return "missing_loss_reason_note";
  }
  return null;
}

/** Ô có thứ đáng tiếc nếu mất không (ghi chú toàn khoảng trắng thì không). */
export function hasUnsavedContent(draft: ConsultationDraft): boolean {
  return draft.notes.trim().length > 0 || hasChoices(draft);
}

function hasChoices(draft: ConsultationDraft): boolean {
  return (
    draft.method !== EMPTY_DRAFT_FIELDS.method ||
    draft.scheduleOption !== EMPTY_DRAFT_FIELDS.scheduleOption ||
    draft.outcome !== null
  );
}

/**
 * Đúng mặc định ⇒ không giữ ô. So ghi chú nguyên văn: bỏ ô khi mới gõ dấu cách là nuốt mất phím của người dùng. Ô từng "chưa rõ" thì
 * giữ cả khi trống: bỏ nó là quên rằng máy chủ có thể đã ghi.
 */
function isDefaultDraft(draft: ConsultationDraft): boolean {
  return draft.notes === "" && !hasChoices(draft) && draft.uncertainSince === null;
}

function canSend(draft: ConsultationDraft, trigger: SaveTrigger, now: number): boolean {
  if (trigger === "timer") {
    // Có thể đã nằm trên máy chủ rồi ⇒ chỉ người dùng, sau khi đã được báo, mới được cho gửi lần nữa.
    if (draft.uncertainSince !== null) return false;
    return draft.phase === "counting" && draft.saveAt !== null && draft.saveAt <= now;
  }
  return draft.phase !== "saving";
}

type Drafts = Record<string, ConsultationDraft>;

interface ConsultationDraftState {
  drafts: Drafts;
  /** Số nơi đang HIỆN form của từng lead (form đăng ký trong effect). */
  openLeadCounts: Record<number, number>;

  editFields: (target: DraftTarget, patch: Partial<DraftFields>) => void;
  /** Chọn kết quả: lượt mới, bỏ lý do cũ. Kết quả từ chối chờ chọn lý do; còn lại đếm từ đầu. */
  selectOutcome: (target: DraftTarget, outcome: DraftOutcome, now: number) => void;
  /** Lý do cụ thể ⇒ đếm từ đầu; bỏ lý do hoặc "Khác" ⇒ dừng đếm. */
  selectLossReason: (key: string, code: string | null, now: number) => void;
  /** "Hoàn tác" của form: bỏ kết quả và lý do, giữ phần còn lại. */
  clearOutcome: (key: string) => void;
  /** "Huỷ" của thông báo: chỉ có tác dụng khi ô còn đang đếm ĐÚNG lượt ấy. */
  cancelCountdown: (key: string, attemptId: number) => void;
  /** Bộ lưu không được gửi ô này nữa: thôi đếm, về "đang ghi", giữ nguyên mọi thứ đã chọn. */
  stopCountdown: (key: string) => void;
  /**
   * Giành quyền gửi: kiểm và chuyển sang "đang lưu" trong CÙNG một lần `set`. Trả ô đã giành, hoặc `null` thì KHÔNG được gửi.
   */
  claimForSave: (
    key: string,
    request: { trigger: SaveTrigger; userId: number | null; now: number }
  ) => ConsultationDraft | null;
  finishSave: (key: string, attemptId: number) => void;
  failSave: (key: string, attemptId: number, failure: SaveFailure, now: number) => void;
  /** Bỏ ĐÚNG nội dung mang số bản ấy: ô vừa đổi thì không bỏ (không bỏ được khi đang lưu). */
  discard: (key: string, revision: number) => void;
  /** Form của lead này đang hiện. Trả hàm huỷ đăng ký. */
  openLead: (leadId: number) => () => void;
}

/** Tăng đơn điệu suốt đời trang, KHÔNG đặt lại khi xoá kho: lượt của phiên trước về muộn không khớp ô nào của phiên sau. */
let lastAttemptId = 0;
function nextAttemptId(): number {
  lastAttemptId += 1;
  return lastAttemptId;
}

let lastRevision = 0;
/** Đóng số bản mới. Mọi lần ghi một ô vào kho đều đi qua đây. */
function revised(draft: ConsultationDraft): ConsultationDraft {
  lastRevision += 1;
  return { ...draft, revision: lastRevision };
}

function newDraft({ userId, leadId, leadName }: DraftTarget): ConsultationDraft {
  return {
    ...EMPTY_DRAFT_FIELDS,
    key: consultationDraftKey(userId, leadId),
    userId,
    leadId,
    leadName,
    outcome: null,
    lossReasonCode: null,
    attemptId: nextAttemptId(),
    phase: "editing",
    saveAt: null,
    failure: null,
    uncertainSince: null,
    revision: 0,
  };
}

function without(drafts: Drafts, key: string): Drafts {
  const rest = { ...drafts };
  delete rest[key];
  return rest;
}

function put(drafts: Drafts, draft: ConsultationDraft): Drafts {
  return isDefaultDraft(draft)
    ? without(drafts, draft.key)
    : { ...drafts, [draft.key]: revised(draft) };
}

const NOT_COUNTING = { phase: "editing", saveAt: null } as const;

/** Kết quả / lý do đã đủ để tự lưu: đếm từ đầu, trừ ô từng "chưa rõ" thì chờ người dùng bấm. */
function countdownFrom(draft: ConsultationDraft, now: number) {
  if (draft.uncertainSince !== null) return NOT_COUNTING;
  return { phase: "counting", saveAt: now + CONSULTATION_COUNTDOWN_MS } as const;
}

/** Bỏ kết quả đã chọn ⇒ lượt mới, về "đang ghi". */
function withoutOutcome(draft: ConsultationDraft): ConsultationDraft {
  return {
    ...draft,
    outcome: null,
    lossReasonCode: null,
    lossReasonNote: "",
    attemptId: nextAttemptId(),
    phase: "editing",
    saveAt: null,
    failure: null,
  };
}

export const useConsultationDraftStore = create<ConsultationDraftState>()((set) => {
  /** Đổi một ô đang có; ô đang lưu thì khoá — thứ đã gửi không được lệch với thứ người dùng thấy. */
  const change = (
    key: string,
    update: (draft: ConsultationDraft) => ConsultationDraft | null
  ) =>
    set((state) => {
      const draft = state.drafts[key];
      if (!draft || draft.phase === "saving") return state;
      const next = update(draft);
      return next ? { drafts: put(state.drafts, next) } : state;
    });

  const changeOrCreate = (
    target: DraftTarget,
    update: (draft: ConsultationDraft) => ConsultationDraft
  ) =>
    set((state) => {
      const key = consultationDraftKey(target.userId, target.leadId);
      const draft = state.drafts[key] ?? newDraft(target);
      if (draft.phase === "saving") return state;
      return {
        drafts: put(state.drafts, {
          ...update(draft),
          leadName: target.leadName ?? draft.leadName,
        }),
      };
    });

  return {
    drafts: {},
    openLeadCounts: {},

    editFields: (target, patch) => changeOrCreate(target, (draft) => ({ ...draft, ...patch })),

    selectOutcome: (target, outcome, now) =>
      changeOrCreate(target, (draft) => ({
        ...withoutOutcome(draft),
        outcome,
        ...(outcome.asksLossReason ? {} : countdownFrom(draft, now)),
      })),

    selectLossReason: (key, code, now) =>
      change(key, (draft) => {
        if (!draft.outcome) return null;
        const counts = code !== null && code !== OTHER_LOSS_REASON_CODE;
        return {
          ...draft,
          lossReasonCode: code,
          attemptId: nextAttemptId(),
          ...(counts ? countdownFrom(draft, now) : NOT_COUNTING),
          failure: null,
        };
      }),

    clearOutcome: (key) => change(key, withoutOutcome),

    cancelCountdown: (key, attemptId) =>
      change(key, (draft) =>
        draft.phase === "counting" && draft.attemptId === attemptId ? withoutOutcome(draft) : null
      ),

    stopCountdown: (key) =>
      change(key, (draft) =>
        draft.phase === "counting" ? { ...draft, ...NOT_COUNTING } : null
      ),

    claimForSave: (key, { trigger, userId, now }) => {
      let claimed = null as ConsultationDraft | null;
      set((state) => {
        const draft = state.drafts[key];
        if (!draft || draft.userId !== userId) return state;
        if (!canSend(draft, trigger, now) || findSaveBlocker(draft) !== null) return state;
        claimed = revised({
          ...draft,
          phase: "saving",
          saveAt: null,
          failure: null,
          // Gửi lại sau khi hỏng là một lượt khác: thông báo lỗi của lượt cũ không còn quyền gì trên ô này.
          attemptId: draft.phase === "failed" ? nextAttemptId() : draft.attemptId,
        });
        return { drafts: { ...state.drafts, [key]: claimed } };
      });
      return claimed;
    },

    finishSave: (key, attemptId) =>
      set((state) =>
        state.drafts[key]?.attemptId === attemptId ? { drafts: without(state.drafts, key) } : state
      ),

    failSave: (key, attemptId, failure, now) =>
      set((state) => {
        const draft = state.drafts[key];
        if (draft?.attemptId !== attemptId || draft.phase !== "saving") return state;
        // Lần này chắc chắn chưa lưu cũng không nói được gì về lần chưa rõ trước đó.
        const uncertainSince = failure.uncertain ? now : draft.uncertainSince;
        const failed = revised({ ...draft, phase: "failed", failure, uncertainSince });
        return { drafts: { ...state.drafts, [key]: failed } };
      }),

    discard: (key, revision) =>
      set((state) => {
        const draft = state.drafts[key];
        if (draft?.revision !== revision || draft.phase === "saving") return state;
        return { drafts: without(state.drafts, key) };
      }),

    openLead: (leadId) => {
      const add = (delta: 1 | -1) =>
        set((state) => {
          const count = (state.openLeadCounts[leadId] ?? 0) + delta;
          const openLeadCounts = { ...state.openLeadCounts };
          if (count > 0) openLeadCounts[leadId] = count;
          else delete openLeadCounts[leadId];
          return { openLeadCounts };
        });
      add(1);
      return () => add(-1);
    },
  };
});

/**
 * Xoá mọi ô — dùng ở các lối thoát phiên. KHÔNG bao giờ ném: người gọi còn các bước dọn phiên phía sau, mà zustand báo người
 * nghe đồng bộ ngay trong `set`.
 */
export function clearConsultationDrafts(): void {
  try {
    useConsultationDraftStore.setState({ drafts: {} });
  } catch {
    // Kho đã rỗng trước khi người nghe chạy; người nghe hỏng thì bỏ qua.
  }
}

// ---------------------------------------------------------------------------
// Form nhờ bộ lưu gửi ngay ("Lưu ngay", Ctrl+Enter)
// ---------------------------------------------------------------------------

const saveRequestListeners = new Set<(key: string) => void>();

/** Bộ lưu đăng ký nhận yêu cầu lưu ngay. Trả hàm gỡ. */
export function onSaveRequest(listener: (key: string) => void): () => void {
  saveRequestListeners.add(listener);
  return () => {
    saveRequestListeners.delete(listener);
  };
}

/** Yêu cầu lưu ngay ô này. Form KHÔNG tự gửi; bộ lưu giành ô bằng `claimForSave` rồi mới gửi. */
export function requestSaveNow(key: string): void {
  for (const listener of [...saveRequestListeners]) listener(key);
}
