/**
 * Gói socket sau đăng nhập (11-12-2026), kế hoạch bản 3 — ca TÍCH HỢP với máy
 * chủ socket.io THẬT (devDependency `socket.io` 4.8.4, owner duyệt).
 *
 * Chạy ở project `node` của Vitest (`vitest.config.ts`): môi trường Node, KHÔNG
 * nạp setup của project jsdom (MSW chặn mạng, giả `window`). Client là
 * `socket.io-client` THẬT trong `SocketService` THẬT; chỉ thay `sonner`, store
 * và `api` (không liên quan tới bắt tay).
 *
 * Kịch bản = đúng lỗi gốc: máy chủ TỪ CHỐI lần bắt tay ĐẦU (middleware
 * `next(new Error(...))` ⇒ gói CONNECT_ERROR ⇒ socket.io-client `destroy()`, không
 * tự thử lại), NHẬN lần hai, rồi phát một sự kiện. Listener gắn SAU khi tạo
 * socket, TRƯỚC lần từ chối — như `SocketHandler`/`useDashboardStats`.
 *
 * Khẳng định: đúng HAI lần bắt tay, listener nhận đúng MỘT sự kiện. Tắt phần
 * tự lành (phần B) ⇒ một lần bắt tay, 0 sự kiện (ca đỏ vì hết giờ chờ).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { createServer, type Server as HttpServer } from "node:http";
import type { AddressInfo } from "node:net";
import { Server as MayChuSocketIo } from "socket.io";

vi.mock("sonner", () => ({
  toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));
vi.mock("@/lib/stores/auth.store", () => ({
  useAuthStore: { getState: () => ({ logout: () => undefined }) },
}));
vi.mock("@/lib/api/client", () => ({
  api: { get: () => Promise.resolve({ data: {} }) },
  SKIP_REPLAY_REAUTH: "qltsSkipReplayReauth",
}));

type ClientModule = typeof import("./client");

const LY_DO_TU_CHOI = "Connection refused by server";

let mayChuHttp: HttpServer | null = null;
let ioMayChu: MayChuSocketIo | null = null;
let soLanBatTay = 0;
let m: ClientModule | null = null;

/** Dựng máy chủ socket.io thật trên cổng loopback tự cấp; trả URL gốc. */
async function dungMayChu(): Promise<string> {
  const http = createServer();
  const sio = new MayChuSocketIo(http, { path: "/socket.io" });
  sio.use((_socket, next) => {
    soLanBatTay += 1;
    // Lần ĐẦU bị từ chối (như cookie vừa bị rotate); các lần sau được nhận.
    if (soLanBatTay === 1) next(new Error(LY_DO_TU_CHOI));
    else next();
  });
  sio.on("connection", (socket) => {
    socket.emit("data_updated", { resource: "lead" });
  });
  await new Promise<void>((resolve) => http.listen(0, "127.0.0.1", () => resolve()));
  mayChuHttp = http;
  ioMayChu = sio;
  const { port } = http.address() as AddressInfo;
  return `http://127.0.0.1:${port}`;
}

beforeEach(async () => {
  soLanBatTay = 0;
  const url = await dungMayChu();
  vi.stubEnv("NEXT_PUBLIC_API_URL", url);
  vi.resetModules();
  m = await import("./client");
});

afterEach(async () => {
  m?.socketService.disconnect();
  m = null;
  vi.unstubAllEnvs();
  const sio = ioMayChu;
  const http = mayChuHttp;
  ioMayChu = null;
  mayChuHttp = null;
  // `sio.close` đóng mọi kết nối rồi đóng luôn máy chủ http gắn với nó.
  if (sio) await new Promise<void>((resolve) => sio.close(() => resolve()));
  else if (http) await new Promise<void>((resolve) => http.close(() => resolve()));
});

describe("tích hợp — máy chủ socket.io THẬT từ chối lần bắt tay đầu", () => {
  it("tự thử lại CHÍNH socket cũ ⇒ đúng 2 lần bắt tay, listener gắn trước lần từ chối nhận đúng 1 sự kiện", async () => {
    // Khoảng chờ lần thử đầu = 1 s + ngẫu nhiên·3 s ⇒ cố định ở 1 s cho ca chạy nhanh.
    vi.spyOn(Math, "random").mockReturnValue(0);
    const client = m!;
    const nhan: unknown[] = [];

    client.socketService.connect();
    // Gắn SAU khi tạo socket, TRƯỚC khi máy chủ kịp từ chối (bắt tay là bất đồng bộ).
    client.socket.on("data_updated", (payload) => nhan.push(payload));

    await vi.waitFor(() => expect(nhan).toHaveLength(1), { timeout: 8000, interval: 50 });
    // Không có lần bắt tay / sự kiện thừa nào ngay sau đó.
    await new Promise((resolve) => setTimeout(resolve, 300));

    expect(soLanBatTay).toBe(2);
    expect(nhan).toEqual([{ resource: "lead" }]);
    expect(client.socket.connected).toBe(true);
  });
});
