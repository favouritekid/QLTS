// src/hooks/useAuth.ts
import { useAuthStore } from "@/lib/stores/auth.store";
import { api } from "@/lib/api/client";
import { isSessionKeptAliveError, noteSessionTransition } from "@/lib/api/refresh";
import { assertLoginResultCurrent, performLoginExchange } from "@/lib/auth/login-exchange";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import {
  captureSessionStamp,
  isApiLoggedOut,
  isStaleSessionStamp,
  type SessionStamp,
} from "@/lib/api/session-flags";
import { leaveForReauth } from "@/lib/auth/reauth-after-session-loss";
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
import { AxiosError } from "axios";
import { triggerBannerCheck, triggerSuspiciousLoginBanner } from "@/components/layouts/SecurityBanner";
import { adminUsersKeys } from "@/hooks/useAdminUsers";
import { isValidRedirect, buildLoginRedirect } from "@/lib/auth/login-redirect";
import { FORCED_PASSWORD_CHANGE_URL } from "@/lib/auth/forced-password-change";
import { homePathForRole } from "@/lib/auth/home-path";
import { AUTH_ME_QUERY_KEY, pickSessionUser } from "@/lib/auth/session-user";
import {
  isSessionUserCurrent,
  shareStampedSessionUser,
  stampInitialSessionUser,
  stampSessionUser,
} from "@/lib/auth/session-user-stamp";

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

export interface UseAuthOptions {
  initialData?: User;
}

/** Ngữ cảnh của một lần cập nhật hồ sơ (`onMutate`): dấu phiên lúc GỬI (lượt 4, T5). */
interface ProfileUpdateContext {
  sentStamp: SessionStamp;
}

export function useAuth(options?: UseAuthOptions) {
  const router = useRouter();
  const queryClient = useQueryClient();

  // ✅ PERF FIX: Granular selectors to avoid re-rendering on unrelated store changes
  const userFromStore = useAuthStore(s => s.user);
  const isAuthenticated = useAuthStore(s => s.isAuthenticated);
  const setAuth = useAuthStore(s => s.setAuth);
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

  // Trả `true` khi backend XÁC NHẬN đã đăng xuất. `mutationFn` nuốt lỗi mạng
  // (người dùng phải rời được trong mọi trường hợp), nên nếu không mang kết quả
  // ra ngoài thì `onSuccess` sẽ báo "đăng xuất thành công" cả khi backend chưa
  // hề nhận được gì — và người đọc log đi điều tra một phiên còn sống sẽ bị
  // dẫn sai hướng ngay từ dòng đầu.
  const logoutMutation = useMutation<boolean, AxiosError<ApiErrorResponse>, void>({
    mutationFn: async () => {
      // ========================================
      // OPTIMISTIC LOGOUT
      // ========================================
      // 1. Block API requests (prevents 401 cascade after cookies cleared)
      // 2. Clear auth state
      // 3. Redirect to login
      // 4. Call logout API (cookies still present, server clears them)
      //
      // Cache is cleared on next LOGIN to avoid data leakage between users.

      // 🚫 STEP 1+2: Chặn request rồi dọn state client — cùng một
      // `clearClientAuthState()` mà `LoginSessionResetGate` và
      // `performSessionExpiredLogout` dùng. Trước đây ba nơi cùng viết tay đúng
      // cặp lệnh này, và chỉ cần một nơi quên thứ tự là hở cửa sổ store-trống
      // -nhưng-request-vẫn-đi.
      clearClientAuthState();

      // 📡 STEP 3: Call logout API (cookies still present, server clears them)
      let backendConfirmed = false;
      try {
        await api.post(API_ENDPOINTS.AUTH.LOGOUT, {}, { withCredentials: true });
        backendConfirmed = true;
      } catch {
        // Ignore - user will be redirected regardless
      }

      // Chỉ khi backend XÁC NHẬN thì phiên mới chắc chắn chết và nhật ký mới
      // được dọn. Logout hỏng ⇒ chưa biết phiên còn hay mất ⇒ giữ nhật ký, vì
      // một bản ghi `ambiguous` bị xoá oan sẽ mở đường cho tab khác POST lại
      // một refresh token mà server có thể đã rotate.
      await noteSessionTransition(
        backendConfirmed ? "logout-success" : "logout-failed",
      );

      // 🚀 STEP 4: Hard redirect - more reliable than router.replace()
      // which can fail if the component unmounts during React re-render.
      // Also clears all JS state (module vars, React state) for a clean login page.
      //
      // Gói C §6.4 (owner R6, 26-11-2026): backend KHÔNG xác nhận ⇒ cookie
      // còn nguyên, và `/login` trần để proxy thấy `access_token` còn hạn rồi
      // đẩy người dùng ngược về dashboard — bấm "Đăng xuất" mà vẫn ở trong.
      // `force_login` để proxy xoá cookie phía trình duyệt. Người dùng ĐÃ chủ ý
      // thoát nên xoá cả `refresh_token` là đúng ý; owner chấp nhận phiên phía
      // server có thể sống tới khi hết hạn. Nhánh xác nhận giữ `/login` trần:
      // backend đã tự xoá cookie.
      window.location.href = backendConfirmed
        ? "/login"
        : buildLoginRedirect(null, { forceLogin: true });
      return backendConfirmed;
    },
    onSuccess: (backendConfirmed: boolean) => {
      // User won't see this because they're already on login page.
      console.log(
        backendConfirmed
          ? "[Logout] Backend đã xác nhận đăng xuất"
          : "[Logout] Đã dọn phía client; backend CHƯA xác nhận",
      );
    },
    onError: (error) => {
      // This should rarely happen since we handle errors in mutationFn
      console.error("[Logout] Mutation error:", error);
    },
    // NOTE: Do NOT clear queryClient here (neither onSuccess nor onSettled).
    // Even in onSettled, dashboard components may still be mounted (~100ms
    // after router.replace). Clearing cache causes observers to refetch
    // after cookies are already gone → spurious 401 errors.
    // Cache is cleared on next LOGIN instead (see loginMutation/verifyMfaMutation).
  });

  // Gói socket việc 1 lượt 4b (K2 — T5): mọi bản người dùng vào bộ đệm `/users/me` mang dấu phiên của lúc GỬI yêu cầu sinh
  // ra nó (`lib/auth/session-user-stamp.ts`). Bản máy chủ dựng sẵn được xét MỘT lần ở đây; lượt 5: chỉ đóng dấu khi lần đăng
  // nhập gần nhất (kỷ nguyên dùng chung) là của đúng người trong bản ấy — B đăng nhập trước lần vẽ đầu ⇒ không đóng dấu.
  stampInitialSessionUser(options?.initialData);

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
    queryFn: async () => {
      // K2 (lượt 4b): dấu phiên chụp TRƯỚC khi gửi — phản hồi về muộn sau khi tab khác đã đăng nhập B mang dấu của A.
      const sentStamp = captureSessionStamp();
      // ✅ SECURITY FIX: Token is in httpOnly cookie, no need to check localStorage
      const { data } = await api.get<MeResponse>(API_ENDPOINTS.USERS.ME);
      // React Query v5 requires queryFn to never return undefined
      if (data === undefined) throw new Error("No user data returned");
      return stampSessionUser(data, sentStamp);
    },
    // K2: chia sẻ cấu trúc như mặc định, mang dấu của bản vừa tới sang đúng đối tượng nằm trong bộ đệm.
    structuralSharing: shareStampedSessionUser,
    enabled: isAuthenticated, // Only check if user is marked as authenticated
    initialData: options?.initialData, // ✅ PHASE 1 - WEEK 3 - DAY 2: SSR support
    staleTime: 5 * 60 * 1000,
    gcTime: 15 * 60 * 1000,
    retry: 1,
    refetchOnWindowFocus: true,
    refetchOnMount: true,
  });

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
    ChangePasswordSchema & { confirm_new_password: string } // Input bao gồm cả confirm password cho validation
  >({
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
      // 4d. Chuyển hướng
      router.push("/login");
    },
    onError: (error) => {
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
      // Codex P3a K5: 409 KHÔNG xoá cookie ⇒ `/login` trần để proxy thấy `access_token` còn hạn rồi đẩy ngược về
      // dashboard (triệu chứng F127). Phiên đã chết thật (409 chỉ sau một lượt đổi đã commit + đã thu hồi mọi phiên)
      // ⇒ `force_login` để proxy xoá cookie, như nhánh không xác nhận của `logoutMutation`.
      if (error.response?.status === 409) {
        clearClientAuthState();
        queryClient.clear();
        router.push(buildLoginRedirect(null, { forceLogin: true }));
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
    UserUpdateProfile,
    ProfileUpdateContext
  >({
    // Gói socket việc 1 lượt 4 (T5 — Codex rà phần chênh lần 8 Q-4): chụp dấu phiên NGAY TRƯỚC khi gửi (React Query gọi
    // `onMutate` trước `mutationFn`) — phản hồi chỉ được ghi vào store khi dấu ấy còn là phiên hiện tại.
    onMutate: () => ({ sentStamp: captureSessionStamp() }),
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
    onSuccess: (updatedUser, _variables, sent) => {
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

      // Cập nhật Zustand store (vẫn giữ để UI phản ứng ngay lập tức).
      // Lượt 4 (T5): store được persist vào `auth-storage` DÙNG CHUNG giữa tab. Phản hồi của phiên A về muộn — sau khi
      // phiên của tab đã đóng (cờ chặn bật, thế hệ mới) hoặc tab khác đã đăng nhập B (kỷ nguyên mới) — không được ghi A
      // trở lại: lần tải lại sau `onRehydrateStorage` sẽ suy ra `isAuthenticated = true` từ chính A, hoặc đè người dùng
      // B. Thiếu dấu (không thể xảy ra với `onMutate` ở trên) ⇒ không ghi; `["auth","me"]` vừa bị làm mới sẽ đồng bộ.
      if (sent && !isApiLoggedOut() && !isStaleSessionStamp(sent.sentStamp)) {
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
    // Gói socket việc 1 lượt 3 (F — Codex Q-5 SỬA 1): phiên của tab ĐÃ ĐÓNG (`clearClientAuthState` bật cờ chặn request)
    // ⇒ KHÔNG chép người dùng từ bộ đệm `/users/me` vào store. Bước dọn xoá store, effect này chạy lại vì store đổi, mà
    // `currentUser` vẫn là bản đệm của phiên vừa chết (truy vấn tắt nhưng dữ liệu còn) ⇒ chép lại A vào `auth-storage` dùng
    // chung ⇒ lần tải lại sau `onRehydrateStorage` suy ra `isAuthenticated = true` từ chính A. Chỉ đăng nhập mới tắt cờ
    // (`markAuthenticatedSession`), và nó dọn bộ đệm TRƯỚC (`onSessionCommitted` ⇒ `queryClient.clear()`) ⇒ cổng này
    // không chặn đồng bộ của phiên mới.
    if (isApiLoggedOut()) return;
    // Gói socket việc 1 lượt 4b (K2 — tiêu chí T5): cờ chặn TẮT chưa đủ. Phản hồi `/users/me` của A gửi trước khi tab khác
    // đăng nhập B mà về TRƯỚC lúc tab này xử lý sự kiện `storage` (cờ còn tắt, thế hệ chưa đổi) ⇒ chép A đè B trong
    // `auth-storage` dùng chung. Chỉ chép bản có dấu phiên lúc gửi CÒN hiện hành (`isStaleSessionStamp` — cùng phép so với
    // T5 lượt 4); bản không dấu ⇒ không chép (`lib/auth/session-user-stamp.ts`).
    if (!currentUser || !isSessionUserCurrent(currentUser)) return;
    if (JSON.stringify(currentUser) !== JSON.stringify(userFromStore)) {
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
    user: pickSessionUser(currentUser, userFromStore),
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
