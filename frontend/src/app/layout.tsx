// src/app/layout.tsx
import type { Metadata, Viewport } from "next";
import { preload } from "react-dom";
import localFont from "next/font/local";
import { Providers } from "./providers"; // Import the Providers component
import { SessionRefreshMarkerCleanup } from "@/components/layouts/SessionRefreshMarkerCleanup";
// Phông chữ tự lưu (src/fonts/, khai @font-face + biến --font-sans / --font-display) — nạp TRƯỚC globals.css.
import "./fonts.css";
import "../styles/globals.css"; // Ensure global styles are imported

const banPha = localFont({ src: "../fonts/inter-latin-c9407645.woff2", variable: "--ban-pha" });

export const metadata: Metadata = {
  title: "QLTS - Quản Lý Tuyển Sinh",
  description: "Hệ thống quản lý tuyển sinh và lead thông minh",
  manifest: "/manifest.json",
  appleWebApp: {
    capable: true,
    statusBarStyle: "default",
    title: "QLTS",
  },
  formatDetection: {
    telephone: false,
  },
};

export const viewport: Viewport = {
  themeColor: "#0ea5e9",
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  // Tải trước ĐÚNG 3 tệp phông trang nào cũng cần ngay — như `subsets` của next/font/google trước đây (Inter latin +
  // vietnamese, Plus Jakarta Sans latin). `new URL(…, import.meta.url)` để bộ build trả ĐÚNG địa chỉ tệp đã phát ra
  // (`/_next/static/media/<tên>.<băm>.woff2`) — cùng tệp mà fonts.css trỏ tới, nên không tải hai lần. Phông tải trước
  // bắt buộc crossOrigin (thiếu ⇒ trình duyệt tải lại lần nữa). Khoá: fonts.guard.test.ts.
  preload(new URL("../fonts/inter-latin-c9407645.woff2", import.meta.url).href, {
    as: "font",
    type: "font/woff2",
    crossOrigin: "anonymous",
  });
  preload(new URL("../fonts/inter-vietnamese-8db00ff4.woff2", import.meta.url).href, {
    as: "font",
    type: "font/woff2",
    crossOrigin: "anonymous",
  });
  preload(new URL("../fonts/plus-jakarta-sans-latin-cd8db90c.woff2", import.meta.url).href, {
    as: "font",
    type: "font/woff2",
    crossOrigin: "anonymous",
  });

  return (
    <html lang="vi" suppressHydrationWarning>
      {/* suppressHydrationWarning often needed with theme providers */}
      <head>
        {/* PWA iOS support */}
        <link rel="apple-touch-icon" href="/icons/icon-192x192.png" />
        <meta name="apple-mobile-web-app-capable" content="yes" />
        <meta name="apple-mobile-web-app-status-bar-style" content="default" />
      </head>
      <body className={`${banPha.variable} font-sans antialiased`}>
        {/* Wrap the children with Providers */}
        <Providers>
          {/* Gỡ marker `_sr` của vòng cứu phiên. Ở root layout để phủ CẢ những
              route được bảo vệ nằm ngoài nhóm `(dashboard)` — `/403`, `/test`. */}
          <SessionRefreshMarkerCleanup />
          {children}
        </Providers>
      </body>
    </html>
  );
}

