# Runbook staging: MATH_STEPS + STACK

Nhánh: `feat/math-steps-stack-pilot`. Đặc tả: `docs/notes/math-steps-stack-pilot.md` (mục 6, 7, 11).
Script: `scripts/stack-staging/` (compose STACK, seed, load test).
Lệnh đánh dấu **CẦN DUYỆT** là lệnh chạm remote hoặc hạ tầng thật: chỉ chạy sau khi người có quyền đồng ý.

## a. Hiện trạng deploy

- Một image duy nhất (`/Dockerfile`) chạy web + api + collab dưới pm2 và nginx (`docker/start.sh`).
- API là **một tiến trình uvicorn** (`apps/api/app.py`, không có `--workers`), nên "mỗi worker" nghĩa là mỗi container/pod API.
- Repo này không có chart Kubernetes và không có định nghĩa staging. `.github/workflows/notify-infra.yaml` chỉ gửi
  `source-update` tới repo hạ tầng riêng (`vars.INFRA_REPO`) khi push vào `dev`/`main` hoặc khi có PR cùng repo.
  **PR từ fork không kích hoạt dispatch.**
- Compose dev: `.learnhouse/docker-compose.dev.yml` (không có STACK).
- **Nhánh này xếp chồng lên `chore/remove-podcasts-and-communities`** (commit `be1eb40cb`, chưa có trong `origin/dev` hay `origin/main`).
  Deploy nó chạy **3 migration**, không phải 1 (xem mục e). Người quyết định phải chọn: staging nhận cả chồng này, hay một nhánh
  rebase lên `origin/dev` không có commit chore (chưa làm, chỉ nêu phương án).

## b. Đẩy nhánh (tự chạy)

Nhánh `fork/feat/math-steps-stack-pilot` đã tồn tại; nhánh local hơn 11 commit, fast-forward, không cần `--force`.

```sh
git fetch fork
git rev-list --left-right --count fork/feat/math-steps-stack-pilot...HEAD   # kỳ vọng: 0  11
git push fork feat/math-steps-stack-pilot          # CẦN DUYỆT (remote)
```

Push lên fork **không** kích hoạt dispatch sang repo hạ tầng. Có hai cách để có image staging:

1. Người sở hữu repo hạ tầng deploy nhánh/commit này (CẦN DUYỆT).
2. Build tay (amd64, vì STACK cũng amd64):
   ```sh
   docker build --platform linux/amd64 -t <registry>/learnhouse:stack-pilot-$(git rev-parse --short HEAD) .
   docker push <registry>/learnhouse:stack-pilot-...      # CẦN DUYỆT (registry)
   ```
   Sau đó người có quyền hạ tầng cập nhật tag image của staging (CẦN DUYỆT).

## c. Deploy STACK

```sh
# trên host/VM staging, mạng riêng với API
STACK_BIND=<IP riêng hoặc 127.0.0.1> STACK_PORT=3080 GOEMAXIMA_QUEUE_LEN=32 \
MAXIMA_CPUS=2 MAXIMA_MEM=2g STACK_CPUS=1 STACK_MEM=1g \
docker compose -f scripts/stack-staging/docker-compose.stack.yml up -d     # CẦN DUYỆT (hạ tầng staging)
docker compose -f scripts/stack-staging/docker-compose.stack.yml ps        # chờ cả hai "healthy"
```

- STACK `/grade` không có xác thực và chạy mã Maxima: **chỉ mạng riêng**, không bao giờ công khai.
- Hai instance: `-p stack2` với `STACK_PORT` khác. API chỉ nhận một `STACK_API_URL`, nên cần load balancer đứng trước
  (nginx upstream, k8s Service). Mỗi instance có maxima riêng.
- Image chỉ có amd64; trên máy Apple Silicon chạy giả lập, chậm hơn nhiều, không dùng để đo.

Kiểm tra sức khoẻ và mạng:

```sh
curl -fsS -o /dev/null -w '%{http_code}\n' http://<stack-host>:3080/sample.php      # 200
# TỪ TRONG container/pod API (đây mới là phép thử mạng thật):
docker exec <api-container> sh -c 'curl -sS -m 8 -o /dev/null -w "%{http_code} %{time_total}s\n" -X POST -H "content-type: application/json" -d "{}" "$STACK_API_URL"'
# k8s: kubectl exec <api-pod> -- sh -c '<cùng lệnh curl>'   # CẦN DUYỆT
```

Kỳ vọng: nhận được một mã HTTP; 500 với body rỗng là bình thường (đã kiểm tra local). Image API có curl; python hệ thống không có httpx (venv ở `/app/api/.venv`).
Timeout hoặc "connection refused" nghĩa là mạng API -> STACK chưa thông (security group, DNS, `STACK_BIND`).

## d. Biến môi trường

| Biến | Giá trị staging | Ghi chú |
|---|---|---|
| `STACK_API_URL` | `http://<stack>:<port>/grade` | Không đặt thì không tạo được đề STACK |
| `STACK_MAX_CONCURRENCY` | mặc định 10, chọn ở mục g | Mỗi pod API. Đầy thì `check_step` trả `check_failed` ngay; chấm bài chờ tối đa 8 giây |
| `GOEMAXIMA_QUEUE_LEN` | mặc định 32 (compose STACK) | Hàng đợi của goemaxima mỗi instance |
| `STACK_TIMEOUT_SECONDS` | 8 (hằng số trong code, không phải env) | |
| `LEARNHOUSE_ASSIGNMENT_REGRADE_DISABLED` | không đặt | Đặt bất kỳ giá trị nào để tắt job chấm lại |
| `LEARNHOUSE_AUTO_MIGRATE` | `false` nếu migrate bằng job riêng | Mặc định `true`: API tự migrate khi khởi động |
| Redis (`LEARNHOUSE_REDIS_CONNECTION_STRING`) | bắt buộc, dùng chung mọi pod | Rate limit (30 lượt/phút/học sinh) và khoá job chấm lại dựa vào Redis |

Tổng số lượt STACK cùng lúc = số pod API x `STACK_MAX_CONCURRENCY`.

## e. Migration

Nhánh này thêm **3** migration theo chuỗi `c7h4n5e6l7r8` -> `p0d9c8a7s6t5` -> `c0m1u2n3i4t5` -> `m4t5h6s7t8e9`:

| Revision | Việc làm | Hoàn tác |
|---|---|---|
| `p0d9c8a7s6t5` remove_podcasts | `drop_table` `podcastepisode`, `podcast` | **Mất dữ liệu** |
| `c0m1u2n3i4t5` remove_community | `drop_table` `discussioncommentvote`, `discussionvote`, `discussionreaction`, `discussioncomment`, `discussion`, `community` | **Mất dữ liệu**; downgrade tạo lại bảng RỖNG |
| `m4t5h6s7t8e9` MATH_STEPS | `COMMIT; ALTER TYPE assignmenttasktypeenum ADD VALUE IF NOT EXISTS 'MATH_STEPS'` | downgrade không làm gì (Postgres không xoá được giá trị enum) |

Hai migration đầu xoá dữ liệu podcast/community thật của staging. **Bắt buộc snapshot/dump DB trước.** Khôi phục các bảng đó
chỉ có một cách: restore từ snapshot.

Quy trình (qua đường deploy thật, không sửa DB tay):

```sh
# 1. Snapshot (CẦN DUYỆT)
pg_dump -Fc "$DATABASE_URL" -f staging-before-stack-pilot.dump   # hoặc snapshot của nhà cung cấp DB
# 2. Trạng thái trước: thoát mã 1 nếu DB chưa ở head của code
cd apps/api && uv run python cli.py migrate --status
# 3. Migrate: bằng job của chart (CẦN DUYỆT) hoặc để API tự chạy lúc khởi động (LEARNHOUSE_AUTO_MIGRATE mặc định true).
#    Thủ công: cd apps/api && uv run python cli.py migrate
# 4. Kiểm tra
cd apps/api && uv run python cli.py migrate --status                 # database == code, mã 0
psql "$DATABASE_URL" -c "SELECT unnest(enum_range(NULL::assignmenttasktypeenum));"   # có MATH_STEPS
```

Migration chạy trong một giao dịch dưới advisory lock, nhiều pod khởi động cùng lúc sẽ lần lượt chờ. Nếu fail, API không khởi động,
pod cũ vẫn phục vụ.

### Rollback (hành vi thật, đọc từ `apps/api/src/core/migrations.py` và `src/core/events/database.py`)

- Enum `MATH_STEPS` không xoá được, để lại vô hại. Nhưng task `MATH_STEPS` tạo trong lúc staging phải xoá TRƯỚC khi chạy code cũ,
  vì model cũ không đọc được giá trị enum này:
  ```sql
  SELECT count(*) FROM assignmenttask WHERE assignment_type = 'MATH_STEPS';
  DELETE FROM assignmenttask WHERE assignment_type = 'MATH_STEPS';   -- submission của task xoá theo (đã kiểm tra: FK assignmenttasksubmission -> assignmenttask là ON DELETE CASCADE)
  ```
  Điểm tổng đã tính vào `assignmentusersubmission` vẫn giữ; chỉ chấp nhận được trên DB staging.
- Image cũ khi khởi động với `LEARNHOUSE_AUTO_MIGRATE` bật gọi `ensure_schema()`, tức `alembic upgrade heads`. DB đang đóng dấu
  `m4t5h6s7t8e9` mà thư mục migration của image cũ không có revision này nên Alembic báo "Can't locate revision" ->
  `SchemaMigrationError` -> **API cũ không khởi động** (và không retry).
- Ba cách thoát, chọn một:
  1. **Restore snapshot** (ưu tiên: lấy lại cả bảng podcast/community) rồi chạy image cũ.
  2. Giữ DB, đưa `alembic_version` về head của image cũ rồi chạy image cũ. Head đó là head của `origin/dev` (đọc từ
     `git show origin/dev:apps/api/migrations/versions`): đã xác nhận là `c7h4n5e6l7r8`
     (chạy `alembic heads` trên checkout `origin/dev` để chắc). **Không** dùng `c0m1u2n3i4t5`: nó cũng chỉ có trên nhánh này.
     ```sql
     UPDATE alembic_version SET version_num = '<head của origin/dev>';
     ```
     Cách này không phục hồi các bảng đã drop; chỉ dùng khi chấp nhận chúng mất.
  3. Cách tạm: chạy image cũ với `LEARNHOUSE_AUTO_MIGRATE=false`. Code cũ khi đó chỉ `create_all` (tạo bảng thiếu, thậm chí tạo lại
     các bảng podcast/community nếu model còn) và không kiểm tra revision, nên khởi động được dù DB đóng dấu revision lạ.
     (Suy ra từ code, chưa chạy thử.)

## f. Seed dữ liệu

Cần: id course/chapter/org trên staging và tài khoản admin. Token và mật khẩu chỉ qua biến môi trường.

```sh
export LH_ADMIN_TOKEN=...                      # hoặc LH_ADMIN_EMAIL + LH_ADMIN_PASSWORD
export LH_LEARNER_PASSWORD=...                 # mật khẩu chung của learner thử
cd apps/api && uv run python ../../scripts/stack-staging/seed_math_steps.py \
  --api https://<staging> --course-id <id> --chapter-id <id> --org-id <id> \
  --learners 10 --learner-prefix stg_load --out stack_seed.json --users-out users.json
```

- Tạo một assignment đã publish, mỗi dạng toán một task `stack_v1` với đúng đề trong `load_test.py` (chuỗi bước khớp đề), rồi ghi
  `stack_seed.json` (`api`, `assignment_uuid`, `course_uuid`, `tasks`) và `users.json` (chỉ email).
- Giới hạn: **đăng ký tối đa 10 tài khoản/giờ/IP** (429 + Retry-After) và **đăng nhập 30 lần/5 phút/IP**. Gặp 429 script dừng sạch;
  chạy lại với `--skip-assignment` để tiếp tục (tài khoản đã có chỉ đăng nhập + ghi danh lại). Cần 100+ learner thì phải nhờ
  người có quyền nới giới hạn cho IP máy test hoặc đi qua nhiều IP: chưa có giải pháp trong repo.
- Các file `/tmp/ui-drive/seed_mathlive.py`, `/tmp/stack-local/*.py` là bản tạm; script này thay `seed_mathlive.py`.
- Trong lúc test thử staging, nhớ xoá assignment seed khi xong (mục e, phần rollback).

## g. Ma trận tải

Chạy từ máy cùng vùng mạng với staging (không phải laptop Wi-Fi), đo STACK bằng `docker stats` song song:

```sh
cd apps/api && uv run python ../../scripts/stack-staging/load_test.py --api https://<staging> \
  --seed stack_seed.json --users users.json --concurrency 20 --duration 60 --think 0 --json-out run_c20.json
docker stats --no-stream stack-staging-stack-1 stack-staging-maxima-1       # tên container thật: docker ps
```

`--self-test` kiểm tra hàm percentile và cách tách previous/current mà không cần mạng.

Số learner: `users >= concurrency x 60 / (30 x (latency + think))`; thấp hơn thì 429 làm sai kết quả (script cảnh báo).
Ví dụ latency 1,5 giây, think 0, 40 virtual learner cần >= 54 tài khoản. Đăng nhập tất cả tài khoản một lần ở đầu và bị giới hạn 30/5 phút/IP.

Bảng 1: 1 pod API, `STACK_MAX_CONCURRENCY=10`, `GOEMAXIMA_QUEUE_LEN=32`, mỗi ô điền
`p50/p95/p99 (s) | %check_failed | %429 | %5xx | req/s | CPU/RAM STACK + maxima`.

| Concurrency | 1 container STACK | 2 container STACK (qua LB) |
|---|---|---|
| 10 | | |
| 20 | | |
| 40 | | |
| 80 | | |

Bảng 2: lặp lại ở concurrency chọn từ bảng 1, đổi `STACK_MAX_CONCURRENCY` và `GOEMAXIMA_QUEUE_LEN` (cần redeploy pod / `up -d` lại STACK).

| `STACK_MAX_CONCURRENCY` | `GOEMAXIMA_QUEUE_LEN` | p95 (graded) | %check_failed | %5xx | Ghi chú |
|---|---|---|---|---|---|
| 5 | 32 | | | | |
| 10 | 16 | | | | |
| 10 | 32 | | | | |
| 10 | 64 | | | | |
| 20 | 32 | | | | |

Script in thêm dòng latency "graded (valid/invalid only)": đó là thời gian STACK thực sự chấm. Dòng "200 only" lẫn cả
`check_failed` bị từ chối tức thì (~0,1 giây) khi pod đã đầy nên làm p50 trông đẹp giả. Sau mỗi lần không phải valid/invalid
(`check_failed`, 4xx, 5xx, timeout, lỗi mạng, 429) learner ảo chờ `max(1, --think)` giây rồi mới gửi tiếp, như học sinh thật.

Quy tắc chọn:

1. Với `--think 0`, số lượt STACK đang chạy xấp xỉ `min(concurrency, số pod x STACK_MAX_CONCURRENCY)`. Phần vượt quá bị từ chối
   nhanh thành `check_failed`: đó là giới hạn đang hoạt động đúng, không phải STACK hỏng. Muốn đo năng lực của chính STACK,
   chạy ma trận với `STACK_MAX_CONCURRENCY` đặt cao (ví dụ 80) trên staging, chọn `C*`, rồi mới đặt giá trị thật.
2. Chọn **concurrency lớn nhất** mà p95 (graded) < ~4 giây, `check_failed` < 1% và không có 5xx; gọi là `C*`.
3. `STACK_MAX_CONCURRENCY = C* / số pod API`.
4. Giả định, cần đối chiếu README goemaxima: `số pod x STACK_MAX_CONCURRENCY <= GOEMAXIMA_QUEUE_LEN x số instance STACK`.
   Chưa kiểm chứng ngữ nghĩa `GOEMAXIMA_QUEUE_LEN`: có thể nó là số tiến trình Maxima khởi động sẵn chứ không phải hàng đợi
   request. Vì vậy dùng cột `GOEMAXIMA_QUEUE_LEN` 16/32/64 ở Bảng 2 để đo, đừng coi bất đẳng thức là chắc chắn.
5. Dòng "sanity" của script (bước đúng không `valid`, bước cuối của chuỗi sai lại `valid`) phải ~0 khi không quá tải; khác 0 ở tải thấp là bug đúng/sai, không phải vấn đề dung lượng.
6. 429 cao nghĩa là thiếu tài khoản (đang đo rate limiter), làm lại với nhiều tài khoản hơn.

## h. Nhiều pod

Cần >= 2 pod API cùng Redis (CẦN DUYỆT để scale).

1. **Rate limit dùng chung qua Redis.** Gửi 40 lượt kiểm tra của MỘT học sinh, xen kẽ giữa hai pod (gọi thẳng IP từng pod, hoặc `kubectl port-forward`
   mỗi pod một cổng). Kỳ vọng khoảng 30 lượt 200, phần còn lại 429 kèm `Retry-After` (có thể lọt thêm ~1 lượt mỗi pod, theo mục 11 đặc tả).
   Xem bộ đếm: `redis-cli GET rate_limit:math_step_check:<user_id>` và `TTL` cùng key (`user_id` là `id` số của học sinh trong response đăng nhập).
   Nếu mỗi pod đếm riêng thì sẽ thấy ~60 lượt 200: nghĩa là Redis chưa dùng chung.
2. **Khoá job chấm lại.** Job chạy mỗi 10 phút (lần đầu sau 2 phút), tối đa 50 bài. Mỗi khung 10 phút chỉ một pod giữ khoá
   `learnhouse:assignments:regrade:<YYYY-MM-DDTHH>:<phút/10>` (`SET NX`, TTL 9 phút):
   `redis-cli --scan --pattern 'learnhouse:assignments:regrade:*'` rồi `TTL`. Log chỉ có dòng
   `Assignment regrade: finalized N deferred submission(s)` khi N > 0, nên muốn thấy pod nào chạy thì phải tạo bài SUBMITTED bị hoãn
   (tắt STACK, nộp bài, bật lại) rồi đếm dòng log ở từng pod: đúng một pod trong mỗi khung. Không có Redis thì mọi pod đều chạy.
3. **STACK nhân theo số pod**: x pod => tối đa x `STACK_MAX_CONCURRENCY` lượt cùng lúc tới STACK (xem quy tắc ở mục g).

## i. Kiểm tra trên điện thoại thật

Đề dùng: task `quadratic`, `abs`, `inequality` trong assignment đã seed. Điền Đạt/Không đạt và ghi chú. Thiết bị/phiên bản: ______

| # | Việc kiểm tra | iOS Safari | Android Chrome |
|---|---|---|---|
| 1 | Bấm vào ô nhập thì bàn phím toán hiện, không che ô nhập | | |
| 2 | Gõ phân số bằng `/`, thoát mẫu số bằng phím mũi tên → | | |
| 3 | Gõ `\|x-1\|` thành trị tuyệt đối (`abs`) | | |
| 4 | Gõ `x^2` (số mũ) | | |
| 5 | Gõ `sqrt` (căn) | | |
| 6 | Gõ `<=` thành dấu ≤ | | |
| 7 | Gõ `or` / `and` | | |
| 8 | Bước đúng hiện valid, bước sai hiện invalid | | |
| 9 | "Lấy lại bước cuối" (take back) xoá bước vừa kiểm tra | | |
| 10 | Bấm kiểm tra liên tục quá 30 lần/phút: thấy thông báo 429 hợp lý, hết `Retry-After` thì dùng lại được | | |
| 11 | Nộp bài và thấy điểm | | |
| 12 | Xoay màn hình khi đang nhập, nội dung giữ nguyên, bàn phím không che | | |
| 13 | Mạng 3G chậm (Developer Tools hoặc Network Link Conditioner): chunk MathLive (~830 KB) tải được; trong lúc tải/lỗi tải thì có ô chữ dự phòng và hướng dẫn | | |

## j. Việc chưa chuẩn bị được / rủi ro

- **Mất dữ liệu**: 2 migration drop bảng podcast/community (mục e). Rollback duy nhất là restore snapshot.
- Không có định nghĩa staging và repo hạ tầng (private) trong repo này; chưa biết cách chart chạy migration job, đặt biến môi trường
  hay mở cổng STACK. Chưa thử `docker build` image đầy đủ ở đây.
- Chưa chạy được ở amd64 thật: toàn bộ số đo local là qua giả lập (Apple Silicon), không dùng để chọn `STACK_MAX_CONCURRENCY`.
- Giới hạn IP: đăng ký 10/giờ, đăng nhập 30/5 phút; khó tạo/đăng nhập 100+ tài khoản từ một máy. Sau reverse proxy, IP client lấy từ
  `X-Forwarded-For` chỉ khi kết nối trực tiếp đến từ proxy tin cậy, nên cả bài test có thể bị tính là một IP.
- Hành vi rollback với `LEARNHOUSE_AUTO_MIGRATE=false` trên code cũ là suy luận từ code, chưa chạy thử.
- Rate limit có thể lọt ~1 lượt mỗi tiến trình khi các request đến cùng lúc; rate limit của `stack_preview` chưa thử với Redis thật.
- STACK ngừng lâu với >50 bài bị hoãn thì bài mới phải chờ; đổi cấu hình chấm điểm chấm lại mọi bài qua STACK ngay trong request của giáo viên.
- Chưa thử bàn phím toán trên máy thật (mục i), chưa kiểm tra giao diện tiếng Ả Rập; menu MathLive chưa dịch.
- Đề vô tỉ `sqrt(x+2)=x` không được hỗ trợ; số thập phân chưa kiểm thử với STACK.
