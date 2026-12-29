/**
 * GĐ2-B — quét TĨNH mã của màn lần xét (thiết kế §6.1 "Không kiểm vai … thêm test tĩnh", khuôn `khong-luu-ma.static.test.ts`):
 *  - không kiểm vai (`.role`, `role ===`, `useAuth`, `ADMIN_ROLES`, `hasAdminAccess`, `isAdmin`) — nút theo `available_actions`;
 *  - không liên kết `/admin/quota-tables` (đính chính §2: chuyển hướng làm mất `?year=`; cán bộ là Thư ký bị proxy chặn);
 *  - không `console.*`.
 * Cùng tệp — nơi đặt màn (thiết kế R4 / KT-5, owner G12): trang ngoài `/admin/*`, proxy cho cán bộ đi tiếp (máy chủ quyết ai xem),
 * mục menu "Lần xét tuyển" ngay dưới "Bảng chỉ tiêu năm".
 *
 * Biến thể phá dự kiến: thêm `{user.role === "admin" && <Nút/>}` vào một tệp của màn ⇒ ĐỎ; đặt trang ở
 * `app/(dashboard)/admin/review-sessions` ⇒ ĐỎ; dời mục menu ⇒ ĐỎ.
 */
import fs from "node:fs"
import path from "node:path"

import { NextRequest } from "next/server"
import { describe, expect, it } from "vitest"

import { navigationConfig } from "@/lib/config/navigation"
import { proxy } from "@/proxy"

const SRC = path.resolve(__dirname, "../..") // frontend/src
const TRANG = "app/(dashboard)/review-sessions"

function tepTrongThuMuc(rel: string): string[] {
  const out: string[] = []
  const di = (d: string) => {
    for (const e of fs.readdirSync(path.join(SRC, d), { withFileTypes: true })) {
      const p = `${d}/${e.name}`
      if (e.isDirectory()) di(p)
      else if (/\.(ts|tsx)$/.test(e.name) && !/\.test\.tsx?$/.test(e.name)) out.push(p)
    }
  }
  di(rel)
  return out
}

const TEP = [
  "lib/zod/review-common.ts",
  "lib/zod/review-sessions.ts",
  "lib/zod/review-selections.ts",
  "lib/zod/review-decision.ts",
  "lib/zod/review-outcome.ts",
  "lib/api/review-sessions.ts",
  "lib/api/review-selections.ts",
  "lib/api/review-outcome.ts",
  "lib/hooks/use-review-sessions.ts",
  "lib/hooks/use-review-selections.ts",
  "lib/hooks/use-review-outcome.ts",
  "lib/hooks/use-review-run-tracker.ts",
  ...tepTrongThuMuc("lib/review-sessions"),
  ...tepTrongThuMuc("lib/review-selections"),
  ...tepTrongThuMuc("components/admission-review"),
  ...tepTrongThuMuc(TRANG),
]

/** Bỏ chú thích (khối + dòng) — chú thích được phép NHẮC tới vai / đường cũ. */
function ma(t: string): string {
  return fs
    .readFileSync(path.join(SRC, t), "utf8")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/(^|[^:])\/\/.*$/gm, "$1")
}

const CAM: [string, RegExp][] = [
  [".role", /\.role\b/],
  ["role ===", /\brole\s*[!=]==?/],
  ["useAuth", /\buseAuth\b/],
  ["ADMIN_ROLES", /\bADMIN_ROLES\b/],
  ["hasAdminAccess", /\bhasAdminAccess\b/],
  ["isAdmin", /\bisAdmin\b/],
  ["/admin/quota-tables", /\/admin\/quota-tables/],
  ["console", /\bconsole\s*\./],
]

describe("màn lần xét — không kiểm vai, không đường /admin/quota-tables", () => {
  it("đủ tệp để quét (không xanh rỗng)", () => {
    for (const bat_buoc of [
      "lib/zod/review-sessions.ts",
      "lib/api/review-sessions.ts",
      "lib/hooks/use-review-sessions.ts",
      "lib/review-sessions/messages.ts",
      "lib/review-sessions/url.ts",
      "lib/review-sessions/floor-draft.ts",
      `${TRANG}/page.tsx`,
      `${TRANG}/_components/ReviewFloorsEditor.tsx`,
      `${TRANG}/_components/ReviewFloorsSection.tsx`,
      // F3
      "lib/hooks/use-review-run-tracker.ts",
      "lib/review-sessions/run-tracking.ts",
      `${TRANG}/[sessionId]/runs/[runId]/page.tsx`,
      `${TRANG}/_components/ReviewRunTrackerBand.tsx`,
      `${TRANG}/_components/ReviewRunsSection.tsx`,
      `${TRANG}/_components/ReviewRunDetailClient.tsx`,
      `${TRANG}/_components/ReviewRunReference.tsx`,
      // F4
      "lib/review-sessions/row-labels.ts",
      `${TRANG}/_components/ReviewRunResults.tsx`,
      `${TRANG}/_components/ReviewRowDrawer.tsx`,
      // S1 — lần xét theo danh sách
      "lib/review-sessions/member-messages.ts",
      `${TRANG}/_components/MemberListSection.tsx`,
      `${TRANG}/_components/MemberPasteDialog.tsx`,
      `${TRANG}/_components/MemberDetailSheet.tsx`,
      `${TRANG}/_components/OldDecisionDialog.tsx`,
      `${TRANG}/_components/OldDecisionFields.tsx`,
    ]) {
      expect(TEP, `thiếu trong danh sách quét: ${bat_buoc}`).toContain(bat_buoc)
    }
    for (const t of TEP) expect(fs.existsSync(path.join(SRC, t)), t).toBe(true)
  })

  it.each(CAM)("không %s", (_ten, mau) => {
    expect(TEP.filter((t) => mau.test(ma(t)))).toEqual([])
  })
})

// ───────────────────────────── nơi đặt màn ─────────────────────────────
function token(role: string): string {
  const b64 = (o: unknown) =>
    Buffer.from(JSON.stringify(o)).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "")
  return `${b64({ alg: "HS256", typ: "JWT" })}.${b64({
    sub: `${role}1`,
    user_id: 25,
    role,
    type: "access",
    jti: "jti-gd2b",
    exp: Math.floor(Date.now() / 1000) + 600,
  })}.sig`
}

describe("màn lần xét — nơi đặt (ngoài /admin) và mục menu", () => {
  it("trang ở app/(dashboard)/review-sessions, KHÔNG dưới /admin", () => {
    expect(fs.existsSync(path.join(SRC, `${TRANG}/page.tsx`))).toBe(true)
    expect(fs.existsSync(path.join(SRC, "app/(dashboard)/admin/review-sessions"))).toBe(false)
  })

  it.each(["/review-sessions", "/review-sessions/3"])(
    "cán bộ (token còn hạn) vào %s ⇒ proxy cho đi tiếp (GĐ2-C mở cho Thư ký là cán bộ; máy chủ quyết ai xem)",
    async (duong) => {
      const req = new NextRequest(new URL(duong, "https://qlts.tnpc.edu.vn"))
      req.cookies.set("access_token", token("officer"))
      const res = await proxy(req)
      expect(res.headers.get("location")).toBeNull()
      expect(res.headers.get("x-middleware-request-x-qlts-pathname")).toBe(duong)
    },
  )

  it("owner G12: mục 'Lần xét tuyển' trỏ /review-sessions, NGAY DƯỚI 'Bảng chỉ tiêu năm' trong cùng nhóm", () => {
    const nhom = navigationConfig.groups.find((g) => g.items.some((i) => i.label === "Bảng chỉ tiêu năm"))
    expect(nhom).toBeDefined()
    const nhan = (nhom?.items ?? []).map((i) => i.label)
    const vt = nhan.indexOf("Bảng chỉ tiêu năm")
    expect(nhan[vt + 1]).toBe("Lần xét tuyển")
    const muc = nhom?.items[vt + 1]
    expect(muc?.href).toBe("/review-sessions")
  })
})

// ───────────── test lần xét dùng máy chủ giả MSW phải chặn request rò (đối chiếu CI F4; quyết định điều phối 25-11) ─────────────
/** Mọi tệp test F0–F4 dùng MSW (đo `git diff --name-only bdbb7774^ 987334fd` ∩ có `@/test/mocks/server`). */
const TEST_MSW_LAN_XET = [
  "app/(dashboard)/quota-tables/_components/QuotaTablesPage.test.tsx",
  `${TRANG}/_components/CreateReviewSessionDialog.test.tsx`,
  `${TRANG}/_components/MemberAdjustmentSection.test.tsx`,
  `${TRANG}/_components/MemberDecisionSection.test.tsx`,
  `${TRANG}/_components/MemberList.test.tsx`,
  `${TRANG}/_components/ReviewFloorsSection.test.tsx`,
  `${TRANG}/_components/ReviewRunDetailClient.test.tsx`,
  `${TRANG}/_components/ReviewRunLauncher.test.tsx`,
  `${TRANG}/_components/ReviewRunResults.test.tsx`,
  `${TRANG}/_components/ReviewSessionCapsSection.test.tsx`,
  `${TRANG}/_components/ReviewSessionDetailClient.test.tsx`,
  `${TRANG}/_components/ReviewSessionOutcomeSection.test.tsx`,
  `${TRANG}/_components/ReviewSessionsListClient.test.tsx`,
  `${TRANG}/_components/ReviewWritesPending.test.tsx`,
  "hooks/academic-info-review-floor-409.test.tsx",
  "lib/hooks/use-review-sessions.test.tsx",
]

/**
 * Câu `import { … } from "@/test/mocks/server"` (nháy đơn hay kép, một hay nhiều dòng). Nhận theo CÂU IMPORT, không theo chuỗi đường dẫn:
 * lượt 2 nhận bằng `.includes(...)` nên tự bắt chính tệp này (đường dẫn nằm trong chú thích và trong hàm nhận diện) ⇒ ĐỎ nhầm.
 */
const IMPORT_MAY_CHU_GIA = /^import\s+(?:type\s+)?\{[^}]*\}\s+from\s+["']@\/test\/mocks\/server["']/m

/** Tệp test (`*.test.ts(x)`) dưới `rel` có import máy chủ giả MSW. */
function tepTestDungMsw(rel: string): string[] {
  const out: string[] = []
  const di = (d: string) => {
    for (const e of fs.readdirSync(path.join(SRC, d), { withFileTypes: true })) {
      const p = `${d}/${e.name}`
      if (e.isDirectory()) di(p)
      else if (/\.test\.tsx?$/.test(e.name) && IMPORT_MAY_CHU_GIA.test(fs.readFileSync(path.join(SRC, p), "utf8"))) out.push(p)
    }
  }
  di(rel)
  return out
}

describe("test lần xét dùng MSW — chặn request rò (không nới lại thành 'warn')", () => {
  it.each(TEST_MSW_LAN_XET)("%s gọi chanRequestRo() ở cấp tệp và KHÔNG tự đặt onUnhandledRequest", (t) => {
    // Biến thể phá: bỏ lời gọi `chanRequestRo()` ở một tệp ⇒ ĐỎ đúng tệp ấy.
    const src = fs.readFileSync(path.join(SRC, t), "utf8")
    expect(src).toContain('import { chanRequestRo } from "@/test/review-sessions-msw"')
    expect(src).toMatch(/^chanRequestRo\(\)/m)
    expect(src).not.toMatch(/onUnhandledRequest/)
  })

  it("mọi tệp test dùng MSW dưới thư mục màn lần xét / lib lần xét đều nằm trong danh sách (tệp mới không lọt)", () => {
    // Biến thể phá: thêm một tệp test import máy chủ giả dưới `review-sessions/` mà không vào danh sách ⇒ ĐỎ.
    const tim = [...tepTestDungMsw(TRANG), ...tepTestDungMsw("lib/review-sessions")]
    expect(tim.length).toBeGreaterThan(0)
    for (const t of tim) expect(TEST_MSW_LAN_XET, `tệp test MSW mới chưa chặn request rò: ${t}`).toContain(t)
  })
})
