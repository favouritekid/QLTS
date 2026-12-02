-- reset-gen-lui-d1.lua — bước L2 runbook LÙI gói D lượt D1 (MỘT nguồn: scripts/reset-gen-lui-d1.sh nạp đúng
-- tệp này; tests/unit/test_reset_gen_lui_d1_tool.py chạy đúng tệp này trên fakeredis).
-- Đổi MỘT khoá reset_gen:{uid} đang giữ thế hệ CHỮ (link do mã D1 cấp, chưa dùng lúc lùi) thành dấu SỐ của R92,
-- GIỮ NGUYÊN hạn (KEEPTTL, Redis >= 6.0; production chạy redis:7-alpine). Khoá giữ số (bộ đếm của mã cũ, hoặc dấu
-- số) hoặc khoá vắng: KHÔNG đụng, trả 0 (không tạo khoá).
-- KEYS[1] = reset_gen:{uid}; ARGV[1] = '1000000000000'
local v = redis.call('GET', KEYS[1])
if not v then return 0 end
if string.match(v, '^%d+$') then return 0 end
redis.call('SET', KEYS[1], ARGV[1], 'KEEPTTL')
return 1
