// src/hooks/useAuth.ts
import { useAuthStore } from "@/lib/stores/auth.store";
import { api, requestSessionStamp } from "@/lib/api/client";
import { isSessionKeptAliveError, isStaleSessionRequestError } from "@/lib/api/refresh";
import { captureSessionStamp, isApiLoggedOut, isStaleSessionStamp, type SessionStamp } from "@/lib/api/session-flags";
import { assertLoginResultCurrent, performLoginExchange } from "@/lib/auth/login-exchange";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { leaveForReauth } from "@/lib/auth/reauth-after-session-loss";
import { attemptLogout } from "@/lib/auth/logout-attempt";
import { API_ENDPOINTS } from "@/lib/api/endpoints";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import type {
  LoginRequest,
  LoginResponse,
  User,
  ApiErrorResponse,
  MeResponse,
  UserCreate,
  ForgotPasswordSchema,
  ResetPasswordSchema,
  ChangePasswordSchema,
  UserUpdateProfile,
} from "@/types/api.types";
import React, { useEffect } from "react";
import axios, { AxiosError } from "axios";
import { triggerBannerCheck, triggerSuspiciousLoginBanner } from "@/components/layouts/SecurityBanner";
import { adminUsersKeys } from "@/hooks/useAdminUsers";
import { isValidRedirect, buildLoginRedirect } from "@/lib/auth/login-redirect";
import { FORCED_PASSWORD_CHANGE_URL } from "@/lib/auth/forced-password-change";
import { homePathForRole } from "@/lib/auth/home-path";
import { AUTH_ME_QUERY_KEY, pickSessionUser } from "@/lib/auth/session-user";
import { useSessionSwitchPending } from "@/hooks/useSessionSwitchPending";
import {
  kickSessionRestoreOnce,
  needsSessionRestore,
  restoreAuthenticatedFromServer,
} from "@/lib/auth/restore-session";
import { RELOGIN_DELAY_MS } from "@/lib/auth/secure-account-outcome";
import { isSessionSwitchPending } from "@/lib/auth/session-switch-notice";

/**
 * Đích sau đăng nhập thành công — MỘT nguồn cho login và verify-mfa.
 *
 * F131: người bị buộc đổi mật khẩu đi THẲNG tới form (bỏ qua cả `?redirect=`):
 * mọi trang khác chỉ nhận 403 rồi mới bị đẩy sang đó.
 */
export function postLoginTarget(
  user: Pick<User, "role" | "password_reset_required">,
  search: string,
): string {
  if (user.password_reset_required === true) {
    return FORCED_PASSWORD_CHANGE_URL;
  }
  const redirect = new URLSearchParams(search).get("redirect");
  // K6: trang chủ theo vai do MỘT bảng quyết (`lib/auth/home-path.ts`) — vai "user" về `/notifications`, vai lạ về `/profile`.
  const defaultPath = homePathForRole(user.role);
  return isValidRedirect(redirect) ? redirect : defaultPath;
}

/**
 * ✅ PHASE 1 - WEEK 3 - DAY 2: Added initialData support for SSR
 */
/** R42: kiểm danh tính sau đăng nhập — `/users/me` bằng cookie vừa nhận. */
async function fetchCurrentUser(): Promise<unknown> {
  const { data } = await api.get<MeResponse>(API_ENDPOINTS.USERS.ME);
  return data;
}

/**
 * `queryFn` của `["auth","me"]` — MỘT hàm cho observer lẫn lượt kích ĐC1 (việc 1 lượt 2, W4.3): sau mỗi phản hồi, thử khôi
 * phục trạng thái đăng nhập bằng dấu phiên trên CHÍNH request này (`restoreAuthenticatedFromServer` tự từ chối ngoài chế độ
 * chuyển phiên, khi đã đăng nhập, khi không chứng minh được cùng phiên hoặc danh tính lệch).
 */
async function fetchMeAndRestore(): Promise<User> {
  const response = await api.get<MeResponse>(API_ENDPOINTS.USERS.ME);
  const data = response.data;
  // React Query v5 requires queryFn to never return undefined
  if (data === undefined) throw new Error("No user data returned");
  restoreAuthenticatedFromServer(data, response.config);
  return data;
}

/**
 * Được chép người máy chủ vừa trả (`/users/me`, `initialData` của trang Hồ sơ, phản hồi cập nhật hồ sơ) vào kho phiên DÙNG
 * CHUNG (`auth-storage`, mọi tab) không? MỘT hàm cho cả hai chỗ chép người trong tệp này (Codex rà mã việc 1, M4 / M6).
 *  - Tab đang RỜI phiên (cờ chặn request bật: vừa dọn phiên, đăng xuất đang chờ, lệch danh tính, tab khác đăng nhập người
 *    khác) ⇒ KHÔNG: phản hồi về sau lần dọn không được ghi lại người vào kho (`f900d543`; ca RS-o).
 *  - Chế độ chuyển phiên mà CHƯA đăng nhập ⇒ KHÔNG: lúc ấy CHỈ cổng khôi phục (`lib/auth/restore-session.ts`) được ghi người
 *    vào kho. Tài liệu sau đọc lại kho với `isAuthenticated = !!user` (`onRehydrateStorage` của `auth.store.ts`) ⇒ một lần
 *    chép ở đây là bật đăng nhập không qua cổng, vòng qua I20 sau một lần tải lại (ca RS-n, RS-q).
 *  - Đã đăng nhập (kể cả trong chế độ chuyển) ⇒ đồng bộ như trước (ca RS-p).
 * Đọc trạng thái NGAY lúc chép, không qua giá trị của lần vẽ: cổng khôi phục chạy trong `queryFn`, trước khi phản hồi tới đây.
 */
function mayWriteServerUserToStore(): boolean {
  if (isApiLoggedOut()) return false;
  if (isSessionSwitchPending() && !useAuthStore.getState().isAuthenticated) return false;
  return true;
}

const AUTH_ME_STALE_MS = 5 * 60 * 1000;
const AUTH_ME_GC_MS = 15 * 60 * 1000;

export interface UseAuthOptions {
  initialData?: User;
}

export function useAuth(options?: UseAuthOptions) {
  const router = useRouter();
  const queryClient = useQueryClient();

  // ✅ PERF FIX: Granular selectors to avoid re-rendering on unrelated store changes
  const userFromStore = useAuthStore(s => s.user);
  const isAuthenticated = useAuthStore(s => s.isAuthenticated);
  const setAuth = useAuthStore(s => s.setAuth);
  // Việc 1 lượt 2 (I18): chế độ chuyển phiên — không tin người trong kho chung, hỏi `/users/me` cả khi kho nói "chưa đăng nhập".
  const switchPending = useSessionSwitchPending();
  // Không giữ selector `logout` nữa: mọi lối thoát phiên đi qua
  // `clearClientAuthState()` để cờ chặn request và store luôn đổi cùng nhau.

  // MFA callback ref - set by LoginForm to intercept MFA responses
  const mfaCallbackRef = React.useRef<{
    onSuccess?: (response: LoginResponse) => void;
  }>({});

  const loginMutation = useMutation<
    LoginResponse,
    AxiosError<ApiErrorResponse>,
    LoginRequest
  >({
    mutationFn: async (credentials: LoginRequest) => {
      const params = new URLSearchParams();
      params.append("username", credentials.username);
      params.append("password", credentials.password);

      // Gói C R41 + R42: MỘT đường cho mọi lần gửi thông tin đăng nhập —
      // khoá đăng nhập dùng chung (chờ refresh đang bay), kỷ nguyên ghi trong
      // mutex, dọn nhật ký (`login-success`), mở phiên, kiểm danh tính
      // `/users/me`. Xem `lib/auth/login-exchange.ts`.
      return performLoginExchange(
        async ({ timeout }) =>
          (
            await api.post<LoginResponse>(API_ENDPOINTS.AUTH.LOGIN, params.toString(), {
              headers: { "Content-Type": "application/x-www-form-urlencoded" },
              withCredentials: true,
              timeout,
            })
          ).data,
        // Dọn cache của phiên trước NGAY TRƯỚC khi mở phiên mới — chống lộ dữ
        // liệu giữa hai tài khoản, và không dọn lúc logout (race 401).
        { fetchMe: fetchCurrentUser, onSessionCommitted: () => queryClient.clear() },
      );
    },
    onSuccess: async (loginResponse: LoginResponse) => {
      // MFA REQUIRED: Don't complete login, let LoginForm handle MFA step
      if (loginResponse.mfa_required && loginResponse.mfa_token) {
        mfaCallbackRef.current.onSuccess?.(loginResponse);
        return; // Stop here - don't setAuth or redirect
      }

      // Dọn cache, mở phiên (R33), dọn nhật ký (`login-success`) và kiểm danh
      // tính đã xong trong `performLoginExchange` — tới đây là phiên đã xác minh.
      // R48 / Codex Q1: kiểm lại dấu phiên NGAY TRƯỚC `setAuth` — một lần đăng
      // nhập khác xong trong lúc chờ ⇒ ném, không hiện người này (form báo lỗi
      // chung, người dùng thử lại).
      assertLoginResultCurrent(loginResponse);
      const { user, login_notification, suspicious_login_count } = loginResponse;

      setAuth(user);
      triggerBannerCheck(user.password_reset_required);
      toast.success("Đăng nhập thành công!");

      if (login_notification) {
        const locationInfo = login_notification.location || "Không rõ vị trí";
        const deviceInfo = login_notification.device || "Không rõ thiết bị";

        // Option-B Commit 6: pass the REAL pending count from the BE
        // response (suspicious_login_count) instead of the hardcoded
        // ``1`` that hid the real backlog. ``?? 1`` defends against an
        // older BE that hasn't shipped Commit 5 yet (banner still
        // shows up, just with the old approximation).
        const pendingCount = suspicious_login_count ?? 1;
        triggerSuspiciousLoginBanner(pendingCount);

        toast.warning(
          `Phát hiện ${pendingCount} đăng nhập đáng ngờ\nIP: ${login_notification.ip_address} - ${locationInfo}\n${deviceInfo}`,
          {
            duration: 15000,
            id: `suspicious-login-${login_notification.login_id}`,
            action: {
              label: "Xem chi tiết",
              onClick: async () => {
                if (login_notification.notification_id) {
                  try {
                    await api.post(API_ENDPOINTS.NOTIFICATIONS.MARK_AS_READ, {
                      notification_ids: [login_notification.notification_id],
                    });
                    queryClient.invalidateQueries({ queryKey: ["notifications"] });
                  } catch (err) {
                    console.error("[useAuth] Failed to mark notification as read:", err);
                  }
                }
                router.push("/settings/security");
              },
            },
          }
        );
      }

      router.push(postLoginTarget(user, window.location.search));
    },
    // No toast here - LoginForm shows inline error via loginError
  });

  // MFA verification mutation
  const verifyMfaMutation = useMutation<
    LoginResponse,
    AxiosError<ApiErrorResponse>,
    { mfa_token: string; code: string }
  >({
    // MFA là lối đăng nhập thành công THỨ HAI (cookie phiên được cấp ở ĐÂY,
    // không ở bước mật khẩu) ⇒ cùng một `performLoginExchange`.
    mutationFn: async (data) =>
      performLoginExchange(
        async ({ timeout }) =>
          (
            await api.post<LoginResponse>(API_ENDPOINTS.AUTH.VERIFY_MFA, data, {
              withCredentials: true,
              timeout,
            })
          ).data,
        { fetchMe: fetchCurrentUser, onSessionCommitted: () => queryClient.clear() },
      ),
    onSuccess: async (loginResponse: LoginResponse) => {
      // R48 / Codex Q1: như `loginMutation` — kiểm lại dấu phiên trước `setAuth`.
      assertLoginResultCurrent(loginResponse);
      const { user, login_notification, suspicious_login_count } = loginResponse;

      setAuth(user);
      triggerBannerCheck(user.password_reset_required);
      toast.success("Đăng nhập thành công!");

      if (login_notification) {
        // Same real-count contract as loginMutation (Option-B Commit 6).
        const pendingCount = suspicious_login_count ?? 1;
        triggerSuspiciousLoginBanner(pendingCount);
        toast.warning(
          `Phát hiện ${pendingCount} đăng nhập đáng ngờ\nIP: ${login_notification.ip_address}`,
          { duration: 15000 }
        );
      }

      router.push(postLoginTarget(user, window.location.search));
    },
    // No toast here - LoginForm shows inline error via verifyMfaError
  });

  // Việc 1 bước 7 (I14 / I15): đăng xuất = dọn trạng thái client NGAY (chặn request trước, cùng hàm với mọi lối thoát phiên),
  // chụp dấu phiên SAU khi dọn (lần dọn sang thế hệ mới — chụp trước thì "Thử lại" luôn thấy dấu cũ), rồi giao một lần gửi cho
  // `attemptLogout`. Máy chủ xác nhận ⇒ `/login` trần; chưa xác nhận ⇒ Ở LẠI với hộp thoại "Thử lại"
  // (`LogoutNotConfirmedDialog`, dựng ở layout dashboard) — lớp đầu web không còn xoá cookie nên rời trang lúc này không đăng
  // xuất được gì. Nhật ký làm mới chỉ được dọn khi máy chủ xác nhận (`logout-success`).
  //
  // KHÔNG xoá bộ đệm React Query ở đây: trang còn mở (hộp thoại), xoá là các truy vấn đang hiển thị tự gọi lại và bị bộ chặn huỷ.
  // Bộ đệm được xoá ở lần ĐĂNG NHẬP kế tiếp.
  const logoutMutation = useMutation<void, AxiosError<ApiErrorResponse>, void>({
    mutationFn: async () => {
      clearClientAuthState();
      const stamp = captureSessionStamp();
      await attemptLogout(stamp);
    },
    onError: (error) => {
      // `attemptLogout` không ném; nhánh này chỉ còn cho lỗi lập trình.
      console.error("[Logout] Mutation error:", error);
    },
  });

  const {
    data: currentUser,
    isLoading: isUserLoading,
    isFetching: isUserFetching,
    error: userError,
    isError: isUserError,
  } = useQuery<
    User, // <<< SỬA LỖI 2: Dùng User từ api.types
    AxiosError<ApiErrorResponse>
  >({
    queryKey: AUTH_ME_QUERY_KEY,
    // ✅ SECURITY FIX: Token is in httpOnly cookie, no need to check localStorage
    queryFn: fetchMeAndRestore,
    // Kho nói đã đăng nhập — HOẶC tài liệu ở chế độ chuyển phiên (kho chung có thể đã bị lần dọn trước lưu rỗng trong khi
    // cookie của một phiên vẫn sống; W4.3).
    enabled: isAuthenticated || switchPending,
    initialData: options?.initialData, // ✅ PHASE 1 - WEEK 3 - DAY 2: SSR support
    staleTime: AUTH_ME_STALE_MS,
    gcTime: AUTH_ME_GC_MS,
    retry: 1,
    refetchOnWindowFocus: true,
    refetchOnMount: true,
  });

  // ĐC1 (owner): chế độ chuyển + chưa đăng nhập + cờ chặn tắt ⇒ kích ĐÚNG MỘT lượt `/users/me` mang dấu phiên cho cả tài liệu,
  // BẤT KỂ bộ đệm (`initialData` của Hồ sơ làm truy vấn "tươi" ⇒ observer không tự gọi). Chốt ở cấp mô-đun
  // (`kickSessionRestoreOnce`) vì `useAuth` có nhiều instance; `fetchQuery` gộp với lượt đang bay của observer.
  useEffect(() => {
    if (!needsSessionRestore()) return;
    kickSessionRestoreOnce(() =>
      queryClient.fetchQuery({
        queryKey: AUTH_ME_QUERY_KEY,
        queryFn: fetchMeAndRestore,
        staleTime: 0,
        gcTime: AUTH_ME_GC_MS,
        retry: 1,
      }),
    );
  }, [queryClient, switchPending, isAuthenticated]);

  const registerMutation = useMutation<
    User, // Backend /register trả về User object
    AxiosError<ApiErrorResponse>,
    UserCreate & { confirm_password: string } // Input bao gồm cả confirm password cho validation
  >({
    mutationFn: async (userData) => {
      // Chỉ gửi các trường mà backend yêu cầu (không gửi confirm_password)
      const apiData: UserCreate = {
        username: userData.username,
        email: userData.email,
        password: userData.password,
        full_name: userData.full_name,
      };
      const response = await api.post<User>(API_ENDPOINTS.AUTH.REGISTER, apiData);
      return response.data; // Trả về user đã tạo
    },
    onSuccess: (newUser) => {
      toast.success(`Đăng ký thành công cho ${newUser.username}! Vui lòng đăng nhập.`);
      // Chuyển hướng người dùng đến trang login sau khi đăng ký thành công
      router.push("/login");
    },
    onError: (error) => {
      // Hiển thị lỗi từ backend (ví dụ: username/email đã tồn tại)
      const errorDetail = error.response?.data?.detail;
      let errorMessage = "Đăng ký thất bại.";

      if (typeof errorDetail === "string") {
        errorMessage = errorDetail;
      } else if (Array.isArray(errorDetail)) {
        // Xử lý lỗi validation nếu backend trả về mảng
        errorMessage = errorDetail.map((e) => e.msg || "Lỗi xác thực").join(", ");
      } else if (error.response?.data?.message) {
        errorMessage = error.response.data.message;
      }

      toast.error(errorMessage);
    },
  });

  const forgotPasswordMutation = useMutation<
    { msg: string }, // Kiểu response thành công từ backend
    AxiosError<ApiErrorResponse>,
    ForgotPasswordSchema
  >({
    mutationFn: async (data: ForgotPasswordSchema) => {
      const response = await api.post<{ msg: string }>(API_ENDPOINTS.AUTH.FORGOT_PASSWORD, data);
      return response.data;
    },
    onSuccess: (data) => {
      toast.success(data.msg || "Email đặt lại mật khẩu đã được gửi (nếu tài khoản tồn tại).");
      // Có thể thêm thông báo hướng dẫn người dùng kiểm tra email
    },
    onError: (error) => {
      let displayMessage = "Không thể gửi email đặt lại mật khẩu.";
      const errorDetail = error.response?.data?.detail;
      const errorMessageFromData = error.response?.data?.message;

      if (typeof errorDetail === "string") {
        displayMessage = errorDetail;
      } else if (
        Array.isArray(errorDetail) &&
        errorDetail.length > 0 &&
        typeof errorDetail[0].msg === "string"
      ) {
        // Xử lý mảng lỗi validation
        displayMessage = errorDetail[0].msg;
      } else if (typeof errorMessageFromData === "string") {
        displayMessage = errorMessageFromData;
      } else if (typeof error.message === "string") {
        displayMessage = error.message;
      }

      toast.error(displayMessage);
    },
  });

  const resetPasswordMutation = useMutation<
    User, // Backend /reset-password trả về User object
    AxiosError<ApiErrorResponse>,
    ResetPasswordSchema & { confirm_new_password: string } // Input bao gồm cả confirm password
  >({
    mutationFn: async (data) => {
      // Chỉ gửi token và new_password cho API
      const apiData: ResetPasswordSchema = { token: data.token, new_password: data.new_password };
      const response = await api.post<User>(API_ENDPOINTS.AUTH.RESET_PASSWORD, apiData);
      return response.data;
    },
    onSuccess: (user) => {
      toast.success(`Đặt lại mật khẩu cho ${user.username} thành công! Vui lòng đăng nhập.`);
      router.push("/login"); // Chuyển về trang login sau khi reset thành công
    },
    onError: (error) => {
      let displayMessage = "Không thể đặt lại mật khẩu.";
      const errorDetail = error.response?.data?.detail;

      if (typeof errorDetail === "string") {
        displayMessage = errorDetail;
      } else if (
        Array.isArray(errorDetail) &&
        errorDetail.length > 0 &&
        typeof errorDetail[0].msg === "string"
      ) {
        // Xử lý mảng lỗi validation
        displayMessage = errorDetail[0].msg;
      } else if (error.response?.data?.message) {
        displayMessage = error.response.data.message;
      } else if (error.response?.status === 401) {
        displayMessage = "Token đặt lại mật khẩu không hợp lệ hoặc đã hết hạn.";
      }

      toast.error(displayMessage);
    },
  });

  const changePasswordMutation = useMutation<
    void,
    AxiosError<ApiErrorResponse>,
    ChangePasswordSchema & { confirm_new_password: string }, // Input bao gồm cả confirm password cho validation
    { sentStamp: SessionStamp }
  >({
    // Việc 1 bước 6 (V5 / I17): dấu phiên chụp LÚC BẤM (không lúc dựng hook) — vế (3) của phép "409 này của phiên cũ?".
    onMutate: () => ({ sentStamp: captureSessionStamp() }),
    mutationFn: async (data) => {
      // Chỉ gửi các trường mà backend yêu cầu (không gửi confirm_new_password)
      const apiData: ChangePasswordSchema = {
        old_password: data.old_password,
        new_password: data.new_password,
      };
      await api.post(API_ENDPOINTS.AUTH.CHANGE_PASSWORD, apiData);
    },
    // 3. Xử lý thành công
    onSuccess: async () => {
      toast.success("Đổi mật khẩu thành công! Đang đăng xuất…");
      // 4b. Cùng một hàm dọn với mọi lối thoát phiên khác — cờ chặn request và
      // store phải luôn đổi cùng nhau, đúng thứ tự.
      clearClientAuthState();
      // 4c. Dọn dẹp cache (React Query)
      queryClient.clear();
      // 4d. Việc 1 lượt 2 (CP): máy chủ đã thu hồi mọi phiên nhưng KHÔNG xoá cookie (S4 `c8aa3f53`: phản hồi 204 trần — cookie
      // còn lại thuộc phiên đã thu hồi, mọi lần dùng đều 401) ⇒ TẢI TÀI LIỆU MỚI `/login` sau đúng quãng chờ của hai màn Bảo
      // mật (người dùng kịp đọc câu báo). Không `router.push`: cờ chặn request sống trên `window`.
      setTimeout(() => window.location.assign("/login"), RELOGIN_DELAY_MS);
    },
    onError: (error, _variables, context) => {
      // Việc 1 bước 6 (V5 / I17): 409 của PHIÊN CŨ (tab khác đã đăng nhập trong lúc request bay) KHÔNG được dọn phiên mới.
      // Ba vế, mỗi vế phủ một ca mà hai vế kia mù (ca H4 / H5):
      //  (1) dấu RIÊNG bộ chặn `client.ts` gắn lên lỗi khi nó đã kết luận "phiên cũ" — đúng cả khi lúc này không đọc được bộ nhớ;
      //  (2) dấu trên `error.config` (lúc request đi) so với bây giờ — phiên đổi SAU bộ chặn;
      //  (3) dấu lúc bấm (`onMutate`) — request chưa kịp mang dấu.
      // "Không biết" (bộ nhớ ném) ở vế (2)/(3) = cùng phiên, như mọi chỗ khác dùng `isStaleSessionStamp`.
      const staleRequest =
        isStaleSessionRequestError(error) ||
        isStaleSessionStamp(requestSessionStamp(error.config)) ||
        (context !== undefined && isStaleSessionStamp(context.sentStamp));
      if (error.response?.status === 409 && staleRequest) {
        toast.error("Yêu cầu đổi mật khẩu không hoàn tất");
        return;
      }

      // 5. Xử lý lỗi (giữ nguyên)
      let displayMessage = "Không thể đổi mật khẩu.";
      const errorDetail = error.response?.data?.detail;
      if (typeof errorDetail === "string") {
        displayMessage = errorDetail;
      } else if (Array.isArray(errorDetail) && errorDetail.length > 0) {
        displayMessage = errorDetail[0].msg;
      } else if (error.response?.data?.message) {
        displayMessage = error.response.data.message;
      }
      toast.error(displayMessage);
      // P3a / R127 câu 3: 409 = mật khẩu vừa được đổi ở nơi khác (máy chủ đã thu hồi phiên này) — đường đổi mật khẩu
      // chỉ trả 409 cho đúng trường hợp ấy (lỗi khác là 400). Đăng xuất NGAY, cùng hàm dọn với nhánh thành công,
      // thay vì để lượt bấm kế tiếp mới đưa về trang đăng nhập.
      // Đích `force_login` = trang kiểm phiên của lớp đầu web (việc 1 lượt 1: lớp đầu web KHÔNG xoá cookie nào; phiên còn
      // sống thì đưa về trang chủ theo vai, chết thì hiện ô đăng nhập).
      // Việc 1 bước 6 (S4.2 c): TẢI TÀI LIỆU MỚI (`location.assign`), không `router.push` — cờ chặn request sống trên `window`,
      // chuyển trong ứng dụng thì cờ còn bật ở trang đăng nhập.
      if (error.response?.status === 409) {
        clearClientAuthState();
        queryClient.clear();
        window.location.assign(buildLoginRedirect(null, { forceLogin: true }));
      }
    },
    onSettled: () => {
      // 6. Xóa logic gọi logoutMutation khỏi onSettled
      // KHÔNG CÒN GÌ Ở ĐÂY
    },
  });

  const updateProfileMutation = useMutation<
    User, // Backend trả về User object sau khi update
    AxiosError<ApiErrorResponse>,
    UserUpdateProfile
  >({
    mutationFn: async (data) => {
      // Tạo FormData để gửi multipart/form-data (hỗ trợ file upload)
      const formData = new FormData();

      if (data.full_name !== undefined) {
        formData.append("full_name", data.full_name || "");
      }
      if (data.phone_number !== undefined) {
        formData.append("phone_number", data.phone_number || "");
      }
      if (data.email !== undefined && data.email) {
        formData.append("email", data.email);
      }
      if (data.avatar) {
        formData.append("avatar", data.avatar);
      }

      // ✅ OPTIONAL ENHANCEMENT (Deep Dive Audit): Removed manual header setting
      // API client now auto-detects FormData and sets multipart/form-data headers
      const response = await api.put<User>(API_ENDPOINTS.PROFILE.UPDATE, formData);
      return response.data;
    },
    onSuccess: (updatedUser) => {
      toast.success("Cập nhật hồ sơ thành công!");

      // ✅ GIẢI PHÁP (Tinh chỉnh DX 1):
      // Thay vì setQueryData, chúng ta invalidate ["auth", "me"].
      // Điều này đảm bảo dữ liệu (avatar, tên) ở sidebar VÀ store
      // được fetch lại 100% chính xác từ server.
      queryClient.invalidateQueries({ queryKey: ["auth", "me"] });

      // ✅ GIẢI PHÁP (Vấn đề 2):
      // Invalidate cache của trang Admin User List.
      // Lần tới khi admin vào trang /admin/users, họ sẽ thấy tên mới.
      queryClient.invalidateQueries({
        queryKey: ["admin", "users", "list"],
      });

      // Invalidate detail cache để admin xem /admin/users/[own-id] thấy data mới ngay
      queryClient.invalidateQueries({
        queryKey: adminUsersKeys.detail(updatedUser.id),
        refetchType: "active",
      });

      // Cập nhật Zustand store (vẫn giữ để UI phản ứng ngay lập tức) — qua CÙNG cổng với hiệu ứng đồng bộ kho bên dưới
      // (Codex M4 / M6, rà §6): chế độ chuyển mà chưa đăng nhập, hoặc tab đang rời phiên ⇒ không ghi người vào kho chung.
      if (mayWriteServerUserToStore()) {
        useAuthStore.getState().setUser(updatedUser);
      }
    },
    onError: (error) => {
      let displayMessage = "Không thể cập nhật hồ sơ.";
      const errorDetail = error.response?.data?.detail;

      if (typeof errorDetail === "string") {
        displayMessage = errorDetail;
      } else if (Array.isArray(errorDetail) && errorDetail.length > 0) {
        displayMessage = errorDetail[0].msg || "Lỗi xác thực";
      } else if (error.response?.data?.message) {
        displayMessage = error.response.data.message;
      }

      toast.error(displayMessage);
    },
  });

  // Lỗi mà interceptor CỐ Ý giữ phiên (refresh hỏng vì 429 RATE_LIMITED / 5xx /
  // mạng đứt → `markSessionKeptAlive`). MỘT nguồn quyết định, dùng cho cả
  // useEffect bên dưới lẫn `isAuthenticated` trả ra: nếu chỉ chặn logout mà vẫn
  // trả `isAuthenticated=false` thì consumer nào đọc cờ đó vẫn coi như đã hết
  // phiên — trái hẳn quyết định "giữ phiên".
  //
  // KHÔNG kèm điều kiện status: interceptor reject CHÍNH refreshError khi nó là
  // 4xx, nên luồng chính của sự cố (429 RATE_LIMITED) tới đây mang status 429,
  // không phải 401; chỉ nhánh 5xx/mạng-đứt mới trả về lỗi gốc 401. Marker tự nó
  // là bằng chứng đủ — production chỉ có `triageRefreshFailure()` gắn nó, và
  // chỉ sau khi đã phân loại là KHÔNG đăng xuất.
  const isUserErrorTransient = isUserError && isSessionKeptAliveError(userError);

  useEffect(() => {
    // Việc 1 bước 7 (LO8): request bị CHÍNH tab huỷ (cờ chặn bật — đăng xuất đang chờ xác nhận, đang chuyển trang) không phải lỗi
    // tải người dùng: không báo gì.
    if (isUserError && userError && axios.isCancel(userError)) return;
    if (isUserError && userError) {
      console.warn("[useAuth] Failed to fetch current user:", userError.response?.status, userError.message);
      // Điểm quyết định logout THỨ HAI (ngoài interceptor). Khi interceptor đã
      // cố ý giữ phiên — refresh hỏng vì 429 RATE_LIMITED / 5xx / mạng đứt —
      // nó reject chính lỗi 401 gốc kèm cờ; đăng xuất ở đây sẽ xoá sạch cache
      // và đá officer về /login đúng tình huống vừa được quyết định là tạm
      // thời (nginx `limit_req` trên /api/ còn trả 503, mà 503 được xếp loại
      // transient). Chỉ báo lỗi nhẹ và để lần thử sau tự phục hồi.
      if (isUserErrorTransient) {
        console.warn("[useAuth] 401 nhưng phiên được giữ (refresh lỗi tạm thời) — không logout");
        toast.error("Hệ thống đang bận. Vui lòng thử lại sau ít phút.");
      } else if (userError.response?.status === 401) {
        // Gói C R11 + R27: CÙNG MỘT lối với interceptor (`leaveForReauth`):
        // dọn state (bật cờ chặn request rồi xoá store) + `/login?reauth=true`
        // — GIỮ `refresh_token`, KHÔNG `force_login`.
        //
        // Vì sao không `force_login`: mọi 401 của `get_current_user`
        // (`Backend_FastAPI/app/core/deps.py`) là CÙNG một
        // `InvalidToken("Could not validate credentials")` ⇒ `INVALID_TOKEN`,
        // dù lý do là phiên bị thu hồi, blacklist, thiếu hàng DB — hay lỗi DB
        // tạm thời (nhánh fail-closed "DB session cross-check failed") và ngoại
        // lệ chung. Không dùng `/login` trần: proxy thấy `access_token` còn hạn
        // sẽ đẩy ngược về dashboard (F127).
        //
        // Thường thì interceptor đã đi lối này cho chính request `/users/me`
        // (lần gửi lại sau refresh vẫn 401), và cờ chặn đã bật ⇒ ở đây
        // `leaveForReauth` trả `false`, không điều hướng lần hai.
        if (leaveForReauth((url) => router.push(url))) {
          toast.error("Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.");
          queryClient.clear();
        }
      } else {
        toast.error("Không thể tải thông tin người dùng.");
      }
    }
  }, [isUserError, userError, isUserErrorTransient, queryClient, router]);

  useEffect(() => {
    // Việc 1 lượt 2 (bước 8, bổ sung) + Codex M4 / M6: chế độ chuyển phiên bật truy vấn cả khi kho rỗng, và `initialData` của
    // Hồ sơ tới đây ngay khi mount. Tab đang RỜI phiên, hoặc chế độ chuyển mà CHƯA đăng nhập ⇒ không chép người vào kho chung
    // (`mayWriteServerUserToStore` — chỉ cổng khôi phục được ghi người vào kho lúc ấy).
    if (!mayWriteServerUserToStore()) return;
    if (currentUser && JSON.stringify(currentUser) !== JSON.stringify(userFromStore)) {
      useAuthStore.getState().setUser(currentUser);
    }
  }, [currentUser, userFromStore]);

  const isLoading =
    loginMutation.isPending ||
    logoutMutation.isPending ||
    registerMutation.isPending ||
    forgotPasswordMutation.isPending ||
    resetPasswordMutation.isPending ||
    changePasswordMutation.isPending ||
    updateProfileMutation.isPending ||
    verifyMfaMutation.isPending ||
    isUserLoading ||
    isUserFetching;

  return {
    // MỘT luật "ai đang đăng nhập" (`pickSessionUser`) — hook nhẹ `useSessionUser` (menu, ba cờ, năm) gọi cùng hàm.
    // Chế độ chuyển phiên ⇒ chỉ `/users/me` (việc 1 lượt 2, I18).
    user: pickSessionUser(currentUser, userFromStore, !switchPending),
    // ✅ SECURITY FIX: No longer check token from localStorage.
    // Ngoại lệ `isUserErrorTransient`: phiên vẫn sống, chỉ là refresh tạm thời
    // hỏng — trả false ở đây sẽ mâu thuẫn với chính quyết định giữ phiên.
    isAuthenticated: isAuthenticated && (!isUserError || isUserErrorTransient),
    isLoading,
    login: (
      credentials: LoginRequest,
      options?: { onSuccess?: (response: LoginResponse) => void }
    ) => {
      mfaCallbackRef.current.onSuccess = options?.onSuccess;
      loginMutation.mutate(credentials);
    },
    loginAsync: loginMutation.mutateAsync,
    verifyMfa: verifyMfaMutation.mutate,
    verifyMfaError: verifyMfaMutation.error,
    resetVerifyMfa: verifyMfaMutation.reset,
    loginError: loginMutation.error,
    resetLogin: loginMutation.reset,
    logout: logoutMutation.mutate,

    registerUser: registerMutation.mutate,
    registerUserAsync: registerMutation.mutateAsync,

    forgotPassword: forgotPasswordMutation.mutate,
    resetPassword: resetPasswordMutation.mutate,
    changePassword: changePasswordMutation.mutate,
    updateProfile: updateProfileMutation.mutate,
    updateProfileAsync: updateProfileMutation.mutateAsync,
    isUpdatingProfile: updateProfileMutation.isPending,
    error:
      loginMutation.error ||
      logoutMutation.error ||
      registerMutation.error ||
      forgotPasswordMutation.error ||
      resetPasswordMutation.error ||
      changePasswordMutation.error ||
      updateProfileMutation.error ||
      verifyMfaMutation.error ||
      userError,
  };
}
