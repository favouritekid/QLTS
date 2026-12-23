/**
 * Kho ghi dở — các luật mà màn hình không cho thấy trực tiếp: giành quyền gửi trong một bước, việc đến muộn của lượt cũ, và khi
 * nào một ô được coi là rỗng.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  clearConsultationDrafts,
  consultationDraftKey,
  hasUnsavedContent,
  useConsultationDraftStore,
  type DraftOutcome,
  type SaveFailure,
} from "./consultation-draft.store";

const LEAD = { userId: 7, leadId: 1, leadName: "Học viên A" };
const KHOA = consultationDraftKey(7, 1);
const HEN: DraftOutcome = {
  id: "sts05",
  name: "Hẹn gọi lại",
  isFinal: false,
  asksLossReason: false,
  requiresLossReason: false,
};
const HONG: SaveFailure = { uncertain: false, reason: "Lead đang bị khoá" };
const NGUNG: DraftOutcome = {
  id: "sts20",
  name: "Ngừng tư vấn",
  isFinal: true,
  asksLossReason: true,
  requiresLossReason: true,
};

const kho = () => useConsultationDraftStore.getState();
const o = () => kho().drafts[KHOA];
const gianh = (trigger: "timer" | "manual", now: number, userId: number | null = 7) =>
  kho().claimForSave(KHOA, { trigger, userId, now });

afterEach(() => {
  useConsultationDraftStore.setState({ drafts: {}, openLeadCounts: {} });
});

describe("giành quyền gửi", () => {
  it("chỉ người gọi đầu tiên giành được, ô chuyển sang đang lưu ngay trong bước ấy", () => {
    kho().selectOutcome(LEAD, HEN, 1000);

    expect(gianh("manual", 1000)).toMatchObject({ phase: "saving", saveAt: null });
    expect(o().phase).toBe("saving");
    expect(gianh("manual", 1000)).toBeNull();
    expect(gianh("timer", 99_000)).toBeNull();
  });

  it("đồng hồ chỉ giành được ô đang đếm đã tới giờ", () => {
    kho().editFields(LEAD, { notes: "x" });
    expect(gianh("timer", 99_000)).toBeNull();
    kho().selectOutcome(LEAD, HEN, 1000);
    expect(gianh("timer", 5999)).toBeNull();
    expect(gianh("timer", 6000)).not.toBeNull();
  });

  it("chưa chọn kết quả, sai người, hoặc không biết ai: không giành được", () => {
    kho().editFields(LEAD, { notes: "x" });
    expect(gianh("manual", 0)).toBeNull();
    kho().selectOutcome(LEAD, HEN, 0);
    expect(gianh("manual", 0, 8)).toBeNull();
    expect(gianh("manual", 0, null)).toBeNull();
    expect(o().phase).toBe("counting");
  });
});

describe("việc đến muộn của lượt cũ", () => {
  it("gửi lại sau khi hỏng là lượt mới: lệnh bỏ nội dung của lượt hỏng không còn tác dụng", () => {
    kho().selectOutcome(LEAD, HEN, 0);
    const cu = gianh("manual", 0)!.attemptId;
    kho().failSave(KHOA, cu, HONG, 0);
    const banCu = o().revision;
    const moi = gianh("manual", 0)!.attemptId;
    kho().failSave(KHOA, moi, HONG, 0);

    expect(moi).not.toBe(cu);
    kho().discard(KHOA, banCu);
    kho().finishSave(KHOA, cu);
    expect(o()).toBeDefined();
    kho().discard(KHOA, o().revision);
    expect(o()).toBeUndefined();
  });

  it("lượt của phiên trước về muộn không đụng tới ô của phiên sau (mã lượt không quay về đầu)", () => {
    kho().selectOutcome(LEAD, HEN, 0);
    const cu = gianh("manual", 0)!.attemptId;
    clearConsultationDrafts();
    kho().selectOutcome(LEAD, HEN, 0);
    gianh("manual", 0);
    kho().finishSave(KHOA, cu);
    kho().failSave(KHOA, cu, HONG, 0);

    expect(o().phase).toBe("saving");
  });

  it("đang lưu thì không sửa, không bỏ, không huỷ được", () => {
    kho().editFields(LEAD, { notes: "đã gửi" });
    kho().selectOutcome(LEAD, HEN, 0);
    const daGianh = gianh("manual", 0)!;
    kho().editFields(LEAD, { notes: "sửa sau khi gửi" });
    kho().selectOutcome(LEAD, NGUNG, 0);
    kho().clearOutcome(KHOA);
    kho().cancelCountdown(KHOA, daGianh.attemptId);
    kho().discard(KHOA, daGianh.revision);

    expect(o()).toBe(daGianh);
  });
});

describe("bỏ nội dung theo số bản", () => {
  it.each<[string, () => void]>([
    ["sửa ghi chú", () => kho().editFields(LEAD, { notes: "chữ mới" })],
    ["sửa rồi sửa lại y như cũ", () => {
      kho().editFields(LEAD, { notes: "chữ mới" });
      kho().editFields(LEAD, { notes: "chữ cũ" });
    }],
    ["đổi cách liên hệ", () => kho().editFields(LEAD, { method: "sms" })],
    ["chọn kết quả", () => kho().selectOutcome(LEAD, HEN, 0)],
  ])("%s sau khi thấy bản cũ: lệnh bỏ bản cũ không còn tác dụng", (_ten, sua) => {
    kho().editFields(LEAD, { notes: "chữ cũ" });
    const daThay = o().revision;
    sua();
    kho().discard(KHOA, daThay);

    expect(o()).toBeDefined();
  });
});

describe("lý do lưu hỏng", () => {
  it.each<[string, () => void]>([
    ["gửi lại", () => void gianh("manual", 0)],
    ["đổi kết quả", () => kho().selectOutcome(LEAD, NGUNG, 0)],
    ["bỏ kết quả", () => kho().clearOutcome(KHOA)],
  ])("%s thì lý do của lượt trước không còn", (_ten, lam) => {
    kho().editFields(LEAD, { notes: "x" });
    kho().selectOutcome(LEAD, HEN, 0);
    kho().failSave(KHOA, gianh("manual", 0)!.attemptId, HONG, 0);
    expect(o()).toMatchObject({ phase: "failed", failure: HONG });
    lam();

    expect(o().failure).toBeNull();
  });
});

describe("ô từng «chưa rõ đã lưu»", () => {
  const CHUA_RO: SaveFailure = { uncertain: true, reason: "Máy chủ báo lỗi" };
  const HOC_PHI = "PRICE_HIGH";
  const guiMaChuaRo = (now: number) => {
    kho().selectOutcome(LEAD, HEN, 0);
    kho().failSave(KHOA, gianh("manual", 0)!.attemptId, CHUA_RO, now);
  };

  it.each<[string, () => void]>([
    ["chọn lại đúng kết quả", () => kho().selectOutcome(LEAD, HEN, 100)],
    ["hoàn tác rồi chọn lại, không có ghi chú", () => {
      kho().clearOutcome(KHOA);
      kho().selectOutcome(LEAD, HEN, 100);
    }],
    ["chọn kết quả khác rồi chọn lý do", () => {
      kho().selectOutcome(LEAD, NGUNG, 100);
      kho().selectLossReason(KHOA, HOC_PHI, 100);
    }],
    ["sửa ghi chú", () => kho().editFields(LEAD, { notes: "sửa" })],
    ["gửi lại rồi bị từ chối", () => kho().failSave(KHOA, gianh("manual", 100)!.attemptId, HONG, 100)],
  ])("%s: vẫn còn cờ, không đếm, đồng hồ không giành được; người dùng thì giành được", (_ten, lam) => {
    guiMaChuaRo(50);
    lam();

    expect(o()).toMatchObject({ uncertainSince: 50, saveAt: null });
    expect(o().phase).not.toBe("counting");
    expect(gianh("timer", 99_000)).toBeNull();
    expect(gianh("manual", 99_000)).not.toBeNull();
  });

  it("dù ô có bị đặt sang đang đếm, đồng hồ vẫn không giành được", () => {
    guiMaChuaRo(50);
    useConsultationDraftStore.setState({
      drafts: { [KHOA]: { ...o(), phase: "counting", saveAt: 60 } },
    });

    expect(gianh("timer", 99_000)).toBeNull();
  });

  it.each<[string, () => void]>([
    ["lưu xong", () => kho().finishSave(KHOA, gianh("manual", 100)!.attemptId)],
    ["bỏ nội dung", () => kho().discard(KHOA, o().revision)],
  ])("%s thì hết cờ: lượt sau tự đếm và tự lưu như thường", (_ten, lam) => {
    guiMaChuaRo(50);
    lam();
    expect(o()).toBeUndefined();
    kho().selectOutcome(LEAD, HEN, 1000);

    expect(o()).toMatchObject({ phase: "counting", uncertainSince: null });
    expect(gianh("timer", 6000)).not.toBeNull();
  });
});

describe("ô rỗng", () => {
  it("về đúng mặc định thì không giữ ô", () => {
    kho().editFields(LEAD, { notes: "a", method: "sms" });
    kho().editFields(LEAD, { notes: "" });
    expect(o()).toBeDefined();
    kho().editFields(LEAD, { method: "phone" });
    expect(kho().drafts).toEqual({});
  });

  it("chỉ có dấu cách: giữ phím đã gõ nhưng không tính là nội dung chưa lưu", () => {
    kho().editFields(LEAD, { notes: "  " });
    expect(o().notes).toBe("  ");
    expect(hasUnsavedContent(o())).toBe(false);
  });
});

it("xoá kho không ném dù người nghe hỏng — bước dọn phiên phía sau vẫn phải chạy", () => {
  kho().editFields(LEAD, { notes: "x" });
  const go = useConsultationDraftStore.subscribe(
    vi.fn(() => {
      throw new Error("người nghe hỏng");
    })
  );
  try {
    expect(() => clearConsultationDrafts()).not.toThrow();
  } finally {
    go();
  }
  expect(kho().drafts).toEqual({});
});
