// src/lib/auth/secure-account-in-flight.ts
/**
 * Gói socket việc 1 lượt 3 (G — Codex Q-5 SỬA 2, owner 12-12-2026): "tab NÀY đang chờ phản hồi `POST
 * /api/security/secure-account` của chính nó".
 *
 * Vì sao: máy chủ thu hồi phiên (`force_logout_*`) rồi phát `password_change_required` cho MỌI socket của tài khoản, cả hai
 * TRƯỚC khi trả phản hồi HTTP (`Backend_FastAPI/app/routers/security.py`, `secure_account`). Socket nhận
 * `password_change_required` thì tải ngay trang form đổi mật khẩu — nếu tab chưa có phản hồi HTTP, nó rời trang Bảo mật
 * trước khi biết máy chủ GIỮ phiên này (`relogin_required = false` ⇒ form dùng được) hay THU HỒI cả phiên này
 * (`relogin_required = true` ⇒ form vô dụng; phải dọn phiên + hẹn giờ đăng nhập lại — và từ lượt này máy chủ không còn tự
 * xoá cookie, nên bỏ lỡ bước ấy là để lại cookie đã thu hồi). Sự kiện socket gửi tới phòng của cả TÀI KHOẢN, không mang câu
 * trả lời ấy; phản hồi HTTP mới là câu trả lời của máy chủ CHO CHÍNH tab đã gửi ⇒ trong lúc chờ, phản hồi HTTP quyết,
 * socket hoãn lệnh điều hướng của nó.
 *
 * Lượt 4 (T3 — owner 12-12-2026, Codex rà phần chênh lần 8 Q-5): yêu cầu đang chờ và lệnh hoãn đều GẮN với phiên sở
 * hữu (dấu phiên). Lượt 3 dùng một bộ đếm và một ô lệnh chung cho mọi phiên của tab: yêu cầu A còn chờ, tab mở phiên B,
 * socket B báo phải đổi mật khẩu ⇒ lệnh của B bị hoãn rồi bị phản hồi thành công của A xoá. Nay:
 *  - lệnh chỉ hoãn khi CHÍNH phiên của nó có yêu cầu đang chờ (`hasPendingRequestOf`); lệnh của phiên khác chạy ngay (và
 *    tự kiểm phiên lúc chạy — `lib/socket/client.ts`);
 *  - phản hồi của một yêu cầu chỉ quyết lệnh hoãn khi nó là yêu cầu CUỐI CÙNG đang chờ của phiên mà lệnh thuộc về;
 *  - mất phản hồi (`failed`) — máy chủ có thể đã thu hồi cả phiên này rồi phản hồi mới mất: lệnh hoãn KHÔNG chạy thẳng tới
 *    form, mà chỉ chạy khi máy chủ còn nhận phiên (`confirmSessionStillOpen`). Phiên đã bị thu hồi ⇒ lần hỏi ấy 401 ⇒ lối
 *    hết phiên chung của API client (refresh 401 ⇒ `/login?force_login=true`) lo; lỗi tạm ⇒ tab ở lại trang Bảo mật (đã
 *    báo lỗi), request kế tiếp tự định tuyến (403 `PASSWORD_CHANGE_REQUIRED` ⇒ form; 401 ⇒ đăng nhập lại).
 *
 * Lượt 5 (T3 — owner 12-12-2026, Codex rà phần chênh lần 9): "HTTP báo lỗi trước, lệnh socket đến sau vẫn phải kiểm phiên A
 * trước khi mở form đổi mật khẩu." Lượt 4 chỉ xử lý thứ tự "lệnh socket tới TRƯỚC, phản hồi mất SAU" (lệnh đang hoãn);
 * mất phản hồi lúc CHƯA có lệnh hoãn thì `settle("failed")` gỡ yêu cầu rồi QUÊN ⇒ lệnh tới sau đi thẳng tới form. Nay kết
 * cục "chưa rõ" được NHỚ theo phiên (dấu lúc gửi, `unresolvedOwners`): lệnh socket tới sau của CÙNG phiên chỉ chạy khi máy
 * chủ còn nhận phiên (`confirmSessionStillOpen`) — cùng một lối với lệnh hoãn (`runAfterConfirmingSession`). Một yêu cầu
 * SAU đó thành công KHÔNG xoá dấu "chưa rõ" (cố ý): giá của việc giữ là một lần hỏi `/users/me` nữa; giá của việc xoá là
 * phải chứng minh phản hồi thành công kia mới hơn lần thu hồi có thể đã xảy ra — không chứng minh được ở tab.
 *
 * Lượt 5 (T4): hẹn giờ đăng xuất trễ của socket hỏi `hasPendingSecureAccountRequestOf` — trang còn chờ phản hồi của CHÍNH
 * phiên vừa dọn thì chưa rời trang (`lib/auth/delayed-force-login.ts`).
 *
 * Tầng chủ sở hữu: tab gửi yêu cầu (phía giao diện). Máy chủ không đổi được thứ tự mà không nới F128 (cắt socket ngay khi
 * cờ đổi mật khẩu bật) hoặc biến lần cắt thành "cắt không báo trước" (đưa tab sang `/session-refresh`).
 *
 * Trạng thái nằm ở module — mỗi tab một bản, KHÔNG dùng chung giữa tab: tab khác không gửi yêu cầu này, socket của chúng đi
 * lối cũ (lệnh thu hồi tới trước đã dọn tab ⇒ dấu socket cũ chặn điều hướng; phiên được giữ ⇒ tới form).
 */
import { isStaleSessionStamp, stampEpochProvesOtherSession, type SessionStamp } from "@/lib/api/session-flags";
import { confirmSessionStillOpen } from "./secure-account-session-probe";

interface PendingRequest {
  owner: SessionStamp;
}

interface DeferredNavigation {
  owner: SessionStamp;
  navigate: () => void;
}

const pendingRequests = new Set<PendingRequest>();
let deferredNavigation: DeferredNavigation | null = null;
/** T3 (lượt 5): dấu lúc gửi của các yêu cầu kết thúc KHÔNG có câu trả lời (`failed`) — xem đầu tệp. */
const unresolvedOwners: SessionStamp[] = [];

/** Kết cục của MỘT yêu cầu: `failed` = không có phản hồi thành công (mạng, 4xx/5xx). */
export type SecureAccountRequestOutcome = "succeeded" | "failed";

/**
 * Hai dấu thuộc CÙNG một phiên của tab: cùng thế hệ, và không dấu nào có kỷ nguyên chứng minh một lần đăng nhập khác so
 * với dấu kia (cùng phép so `stampEpochProvesOtherSession` với `isStaleSessionStamp`, theo cả hai chiều).
 */
function sameSession(a: SessionStamp, b: SessionStamp): boolean {
  return (
    a.generation === b.generation &&
    !stampEpochProvesOtherSession(a, b.epoch) &&
    !stampEpochProvesOtherSession(b, a.epoch)
  );
}

function hasPendingRequestOf(owner: SessionStamp): boolean {
  for (const request of pendingRequests) {
    if (sameSession(request.owner, owner)) return true;
  }
  return false;
}

/**
 * T4 (lượt 5): tab còn chờ phản hồi "Bảo mật tài khoản" của phiên mà `owner` nói tới không — cùng phép so phiên với lệnh
 * hoãn (`sameSession`). Hẹn giờ đăng xuất trễ của socket hỏi bằng dấu chụp NGAY TRƯỚC bước dọn của nó.
 */
export function hasPendingSecureAccountRequestOf(owner: SessionStamp): boolean {
  return hasPendingRequestOf(owner);
}

/** T3 (lượt 5): nhớ kết cục "chưa rõ" của phiên `owner`. Dấu đã cũ (phiên ấy không còn là phiên của tab) thì bỏ. */
function rememberUnresolvedOutcome(owner: SessionStamp): void {
  forgetStaleUnresolvedOutcomes();
  unresolvedOwners.push(owner);
}

function forgetStaleUnresolvedOutcomes(): void {
  for (let i = unresolvedOwners.length - 1; i >= 0; i--) {
    if (isStaleSessionStamp(unresolvedOwners[i])) unresolvedOwners.splice(i, 1);
  }
}

/** T3 (lượt 5): phiên của `owner` có yêu cầu nào kết thúc mà máy chủ chưa trả lời không. */
function hasUnresolvedOutcomeOf(owner: SessionStamp): boolean {
  forgetStaleUnresolvedOutcomes();
  return unresolvedOwners.some((unresolved) => sameSession(unresolved, owner));
}

/** Mất phản hồi: chỉ đưa tới form khi máy chủ còn nhận phiên này. Lệnh tự kiểm lại phiên của nó lúc chạy. */
async function runAfterConfirmingSession(deferred: DeferredNavigation): Promise<void> {
  if (!(await confirmSessionStillOpen())) return;
  deferred.navigate();
}

/**
 * Đánh dấu tab bắt đầu chờ phản hồi cho phiên `owner` (dấu lúc GỬI); trả hàm báo kết cục (gọi nhiều lần chỉ tính lần đầu).
 * Khi yêu cầu kết thúc mà phiên của lệnh hoãn không còn yêu cầu nào đang chờ:
 *  - `succeeded`: BỎ lệnh — phản hồi HTTP quyết (`secureAccountOutcome`): giữ phiên ⇒ trang tự tới form sau 2 s (hẹn giờ
 *    kiểm lại phiên, `startSecureAccountPasswordChange`); thu hồi cả phiên này ⇒ dọn phiên + hẹn giờ đăng nhập lại;
 *  - `failed`: không có câu trả lời nào ⇒ hỏi máy chủ phiên còn sống không, còn ⇒ chạy lệnh (xem đầu tệp).
 * Lệnh của phiên KHÁC không bị yêu cầu này đụng tới: nó chỉ có thể đang hoãn khi phiên của nó còn yêu cầu đang chờ.
 *
 * T3 (lượt 5): `failed` được NHỚ theo phiên TRƯỚC mọi điều kiện về lệnh hoãn — kể cả khi chưa có lệnh nào đang hoãn (lệnh
 * socket tới SAU vẫn phải hỏi máy chủ, `navigateUnlessSecureAccountPending`).
 */
export function beginSecureAccountRequest(
  owner: SessionStamp,
): (outcome: SecureAccountRequestOutcome) => void {
  const request: PendingRequest = { owner };
  pendingRequests.add(request);
  return (outcome) => {
    if (!pendingRequests.delete(request)) return;
    const deferred = deferredNavigation;
    if (!deferred || hasPendingRequestOf(deferred.owner)) return;
    if (outcome === "failed") rememberUnresolvedOutcome(owner);
    deferredNavigation = null;
    if (outcome === "failed") void runAfterConfirmingSession(deferred);
  };
}

/**
 * Lối điều hướng tới form đổi mật khẩu của socket. `owner`: dấu GỐC của socket phát lệnh.
 *  - lệnh không còn thuộc phiên hiện tại ⇒ chạy NGAY: không hoãn, không đụng ô lệnh — lệnh tự kiểm phiên lúc chạy và bỏ qua;
 *  - phiên của lệnh đang chờ phản hồi "Bảo mật tài khoản" của chính nó ⇒ hoãn (giữ lệnh MỚI NHẤT);
 *  - (T3, lượt 5) phiên của lệnh có yêu cầu đã kết thúc mà KHÔNG có câu trả lời ⇒ chỉ chạy khi máy chủ còn nhận phiên;
 *  - còn lại ⇒ chạy ngay.
 */
export function navigateUnlessSecureAccountPending(owner: SessionStamp, navigate: () => void): void {
  if (isStaleSessionStamp(owner)) {
    navigate();
    return;
  }
  if (hasPendingRequestOf(owner)) {
    deferredNavigation = { owner, navigate };
    return;
  }
  if (hasUnresolvedOutcomeOf(owner)) {
    void runAfterConfirmingSession({ owner, navigate });
    return;
  }
  navigate();
}
