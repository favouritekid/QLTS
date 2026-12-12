// @vitest-environment jsdom
/**
 * Gói socket việc 1 lượt 4b (K2 — tiêu chí T5 của owner, 12-12-2026): dấu phiên của bản người dùng trong bộ đệm `/users/me`
 * (`session-user-stamp.ts`). Các ca ở `hooks/useAuth.dong-phien.test.tsx` đo đường thật qua `useAuth`; ở đây khoá ba tính chất
 * mà đường ấy không phân biệt được — mỗi ca MỘT tính chất:
 *  K2-khong-dau          bản KHÔNG mang dấu ⇒ không hiện hành (fail-closed: lối ghi bộ đệm mới quên đóng dấu thì không chép);
 *  K2-dau-khong-lam-moi  bản máy chủ dựng sẵn đã đóng dấu, tab khác đăng nhập lại (lượt 5: CÙNG tài khoản — để phép chứng
 *                        minh danh tính của lượt 5 không che vế "không làm mới"), vẽ lại ⇒ dấu KHÔNG được làm mới;
 *  K2-chia-se-bang-nhau  phản hồi có nội dung BẰNG bản trong bộ đệm ⇒ bộ đệm giữ bản cũ, bản cũ mang dấu của phản hồi.
 * Đối chứng: K2-dau-hien-hanh — bản đóng dấu lúc gửi, chưa có gì đổi ⇒ hiện hành.
 * Biến thể phá dự kiến (tệp dự đoán lượt 4b): coi thiếu dấu là hiện hành ⇒ K2-khong-dau ĐỎ; luôn đóng dấu lại bản dựng sẵn ⇒
 * K2-dau-khong-lam-moi ĐỎ; chỉ chuyển dấu khi ghép bản MỚI ⇒ K2-chia-se-bang-nhau ĐỎ.
 *
 * Lượt 5 (T5 — owner 12-12-2026): bản dựng sẵn chỉ được đóng dấu khi lần đăng nhập gần nhất là của đúng người trong bản
 * (`stampInitialSessionUser`). Ca dùng đường thật: `hooks/useAuth.dong-phien.test.tsx` (V4-ssr-*). Ở đây thêm:
 *  V4-khong-biet-ky-nguyen  kỷ nguyên đăng nhập không có (`localStorage` trống) ⇒ không chứng minh được ⇒ không hiện hành.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { captureSessionStamp, readLoginEpoch, writeNewLoginEpoch } from "@/lib/api/session-flags";

import {
  isSessionUserCurrent,
  shareStampedSessionUser,
  stampInitialSessionUser,
  stampSessionUser,
} from "./session-user-stamp";

/** Mỗi ca một đối tượng MỚI (dấu gắn theo đối tượng). */
function nguoiA(): { id: number; username: string } {
  return { id: 25, username: "officer1" };
}

beforeEach(() => {
  window.localStorage.clear();
  writeNewLoginEpoch(25);
});

afterEach(() => {
  window.localStorage.clear();
});

describe("dấu phiên của bản người dùng trong bộ đệm /users/me (K2, T5)", () => {
  it("K2-dau-hien-hanh (đối chứng): bản đóng dấu lúc gửi, chưa có lần đăng nhập nào khác ⇒ hiện hành", () => {
    const ban = stampSessionUser(nguoiA(), captureSessionStamp());

    expect(isSessionUserCurrent(ban)).toBe(true);
  });

  it("K2-khong-dau: bản người dùng KHÔNG mang dấu phiên ⇒ không hiện hành (không được chép vào auth-storage)", () => {
    expect(isSessionUserCurrent(nguoiA())).toBe(false);
  });

  it("K2-dau-khong-lam-moi: bản máy chủ dựng sẵn đã đóng dấu; tab khác đăng nhập lại (cùng tài khoản); vẽ lại ⇒ dấu KHÔNG được làm mới", () => {
    const banDungSan = nguoiA();
    stampInitialSessionUser(banDungSan);
    expect(isSessionUserCurrent(banDungSan), "tiền đề: lần vẽ đầu đóng dấu phiên hiện tại").toBe(true);

    const kyNguyenB = writeNewLoginEpoch(25);
    expect(readLoginEpoch(), "tiền đề: kỷ nguyên hiện tại là của lần đăng nhập mới").toBe(kyNguyenB);
    // Lần vẽ lại của `useAuth` (cùng bản dựng sẵn trong props).
    stampInitialSessionUser(banDungSan);

    expect(isSessionUserCurrent(banDungSan)).toBe(false);
  });

  it("V4-khong-biet-ky-nguyen: không có kỷ nguyên đăng nhập nào ⇒ bản dựng sẵn KHÔNG được đóng dấu (không chứng minh được)", () => {
    window.localStorage.clear();
    const banDungSan = nguoiA();

    stampInitialSessionUser(banDungSan);

    expect(isSessionUserCurrent(banDungSan)).toBe(false);
  });

  it("K2-chia-se-bang-nhau: phản hồi có nội dung BẰNG bản trong bộ đệm ⇒ bộ đệm giữ bản cũ, và bản cũ mang dấu của phản hồi", () => {
    const banCu = stampSessionUser(nguoiA(), captureSessionStamp());
    // Cùng người đăng nhập lại (kỷ nguyên mới) ⇒ dấu của bản cũ hết hiện hành.
    writeNewLoginEpoch(25);
    expect(isSessionUserCurrent(banCu), "tiền đề: dấu của bản cũ không còn hiện hành").toBe(false);
    const phanHoi = stampSessionUser(nguoiA(), captureSessionStamp());

    const trongBoDem = shareStampedSessionUser(banCu, phanHoi);
    expect(trongBoDem, "tiền đề: chia sẻ cấu trúc giữ NGUYÊN bản cũ khi nội dung bằng nhau").toBe(banCu);

    expect(isSessionUserCurrent(trongBoDem)).toBe(true);
  });
});
