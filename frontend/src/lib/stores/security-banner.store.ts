// src/lib/stores/security-banner.store.ts
/**
 * Store theo dõi trạng thái hiện/ẩn của banner bảo mật — KHAI BÁO store (chuyển từ `components/layouts/SecurityBanner.tsx`,
 * nợ việc 1 / gói V, V-6: mọi store zustand nằm dưới `lib/stores/`; khoá tĩnh `zustand-chi-trong-lib-stores.static.test.ts`).
 *
 * Giữ NGUYÊN khoá lưu `security-banner-storage` và `sessionStorage` — đổi một trong hai là làm rơi trạng thái banner
 * đang có của người dùng giữa hai lần điều hướng. Hành vi (khi nào hiện, hạn tắt 24 giờ, ưu tiên `password_reset`) vẫn
 * nằm ở `components/layouts/SecurityBanner.tsx`, nơi gọi store này.
 */
import { create } from "zustand";
import { persist, createJSONStorage } from "zustand/middleware";

/**
 * Banner type determines which alert is shown.
 * Priority: password_reset > suspicious_login
 */
export type BannerType = "password_reset" | "suspicious_login" | null;

/**
 * Store to track security banner visibility state globally.
 * Persisted to sessionStorage to survive client-side navigation.
 */
export interface SecurityBannerStore {
  isVisible: boolean;
  bannerType: BannerType;
  suspiciousCount: number;
  setVisible: (visible: boolean) => void;
  setBannerType: (type: BannerType) => void;
  setSuspiciousCount: (count: number) => void;
}

export const useSecurityBannerStore = create<SecurityBannerStore>()(
  persist(
    (set) => ({
      isVisible: false,
      bannerType: null,
      suspiciousCount: 0,
      setVisible: (visible: boolean) => set({ isVisible: visible }),
      setBannerType: (bannerType: BannerType) => set({ bannerType }),
      setSuspiciousCount: (suspiciousCount: number) => set({ suspiciousCount }),
    }),
    {
      name: "security-banner-storage",
      storage: createJSONStorage(() => sessionStorage),
    }
  )
);
