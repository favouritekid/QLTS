/**
 * Nhãn `warning` đọc được ở cả hai nền: tính tương phản từ giá trị THẬT trong `styles/themes/*.css` và lớp THẬT của `badgeVariants`.
 * Lớp trỏ tới bậc màu không có trong thang (vd. `warning-900`, vắng ở cả tệp nền lẫn `tailwind.config.ts`) thì không đổi gì — đúng ca đã
 * làm nhãn này khó đọc ở nền tối.
 */
import fs from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"

import { badgeVariants } from "./badge"

type Nen = "light" | "dark"

function bangMau(nen: Nen): Map<string, string> {
  const css = fs.readFileSync(path.resolve(__dirname, `../../styles/themes/${nen}.css`), "utf8")
  return new Map([...css.matchAll(/--(warning-\d+):\s*(#[0-9a-f]{6})/gi)].map((m) => [m[1], m[2]]))
}

/** Màu hiệu lực của `bg-…` / `text-…`: lớp thường, rồi lớp `dark:` nếu đang ở nền tối và bậc màu có thật. */
function mauHieuLuc(lop: string[], loai: "bg" | "text", nen: Nen): string {
  const mau = bangMau(nen)
  const lay = (tien: string) =>
    lop.filter((l) => l.startsWith(`${tien}${loai}-warning-`)).map((l) => mau.get(l.slice(`${tien}${loai}-`.length).split("/")[0]))
  const ung = [...lay(""), ...(nen === "dark" ? lay("dark:") : [])].filter((m) => m !== undefined)
  expect(ung.length).toBeGreaterThan(0)
  return ung[ung.length - 1] as string
}

function doSang(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const v = parseInt(hex.slice(i, i + 2), 16) / 255
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

describe("Badge warning — tương phản chữ / nền", () => {
  it.each<Nen>(["light", "dark"])("nền %s ≥ 4,5", (nen) => {
    const lop = badgeVariants({ variant: "warning" }).split(/\s+/)
    const [cao, thap] = [mauHieuLuc(lop, "text", nen), mauHieuLuc(lop, "bg", nen)].map(doSang).sort((a, b) => b - a)
    expect((cao + 0.05) / (thap + 0.05)).toBeGreaterThanOrEqual(4.5)
  })
})
