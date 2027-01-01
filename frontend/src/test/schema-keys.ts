/** CHỈ cho test: soi khuôn dữ liệu của giao diện theo từng khoá của một thân mẫu. */

/** Mọi khoá ở mọi tầng của `o`: [đường dẫn, bản sao thiếu ĐÚNG khoá ấy]. Mảng ⇒ xét phần tử đầu (các phần tử cùng khuôn). */
export function thieuTungKhoa(o: unknown, duong = ""): [string, unknown][] {
  if (Array.isArray(o)) {
    return o.length === 0 ? [] : thieuTungKhoa(o[0], `${duong}[0]`).map(([d, moi]) => [d, [moi, ...o.slice(1)]])
  }
  if (o === null || typeof o !== "object") return []
  return Object.entries(o).flatMap(([k, v]): [string, unknown][] => {
    const thieu = { ...o } as Record<string, unknown>
    delete thieu[k]
    return [[`${duong}.${k}`, thieu], ...thieuTungKhoa(v, `${duong}.${k}`).map(([d, moi]): [string, unknown] => [d, { ...o, [k]: moi }])]
  })
}
