# 장애 보고서 초안

## 요약
2026-11-05 23:09:48 ~ 23:31:13 (KST)에 gateway가 `POST /api/orders` 요청에 503을 229건 반환했습니다. 영향받은 주문 시도는 138건입니다.
payment-worker v2.14.0 배포 때 설정이 함께 바뀌어 `db_pool_max`가 50에서 5로 줄었습니다. 이 때문에 DB 커넥션 풀이 고갈된 것이 원인으로 보입니다.
v2.13.2로 롤백하자 `db_pool_max`가 50으로 돌아왔고, 그 직후 에러가 멈췄습니다.

## 영향
- 실패 응답 수: 229건
- 영향받은 주문 시도: 138건
- 장애 구간: 2026-11-05 23:09:48 ~ 23:31:13 (KST)
- 장애 구간 밖에서도 같은 형태의 실패가 1건 있었습니다. 이 건은 위 집계에 넣지 않았습니다.
- 같은 원인으로 `GET /api/payments/status`도 503을 18건 반환했습니다. 이 건도 위 집계에 넣지 않았습니다.

## 타임라인
| 시각(KST) | 서비스 | 일어난 일 | 근거 로그 |
|---|---|---|---|
| 22:00:02 | payment-worker | 기존 v2.13.2 설정을 불러옴. `db_pool_max`=50(정상 상태 기준값) | `{"ts": "2026-11-05T13:00:02.118+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}` |
| 23:08:17 | payment-worker | CI가 v2.14.0 배포를 시작함 | `{"ts": "2026-11-05T14:08:17.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy started", "version": "v2.14.0", "by": "ci"}` |
| 23:08:31 | payment-worker | v2.14.0 배포를 마침 | `{"ts": "2026-11-05T14:08:31.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy finished", "version": "v2.14.0"}` |
| 23:08:31 | payment-worker | v2.14.0 설정을 불러옴. `db_pool_max`가 50에서 5로 줄어듦 | `{"ts": "2026-11-05T14:08:31.844+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.14.0", "db_pool_max": 5}` |
| 23:09:40 | payment-worker | 첫 DB 커넥션 풀 고갈 경고(in_use=5, max=5, waiting=23). 배포 후 약 69초 지난 시점 | `{"ts": "2026-11-05T14:09:40.000+00:00", "level": "warn", "svc": "payment-worker", "msg": "db pool exhausted", "in_use": 5, "max": 5, "waiting": 23}` |
| 23:09:48 | payment-worker | 커넥션을 2500ms 안에 얻지 못해 타임아웃 발생(P-770537) | `{"ts": "2026-11-05T14:09:48.434+00:00", "level": "error", "svc": "payment-worker", "msg": "acquire connection timeout after 2500ms", "payment_id": "P-770537", "waiting": 21}` |
| 23:09:48 | order-api | payment-worker 호출이 3000ms 만에 타임아웃으로 실패함(req=r5522591) | `2026-11-05 23:09:48,932 ERROR [http-17] req=r5522591 payment call failed: timeout after 3000ms (payment-worker)` |
| 23:09:48 | gateway | 같은 요청(req=r5522591)의 `POST /api/orders`에 503을 반환함. 첫 실패 응답이며 장애 구간이 시작됨 | `2026-11-05T14:09:48.943Z gw POST /api/orders 503 3021ms req=r5522591 idem=ik-58537` |
| 23:09:55 | gateway | `GET /api/payments/status`에도 503을 반환함. 같은 풀 고갈이 이 엔드포인트에서도 드러남 | `2026-11-05T14:09:55.781Z gw GET /api/payments/status 503 2528ms req=r8f1fcef idem=-` |
| 23:30:12 | payment-worker | oncall이 v2.13.2로 롤백을 요청함 | `{"ts": "2026-11-05T14:30:12.880+00:00", "level": "info", "svc": "payment-worker", "msg": "rollback requested", "target": "v2.13.2", "by": "oncall"}` |
| 23:31:02 | payment-worker | v2.13.2 롤백 배포를 마침 | `{"ts": "2026-11-05T14:31:02.551+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy finished", "version": "v2.13.2"}` |
| 23:31:03 | payment-worker | v2.13.2 설정을 불러옴. `db_pool_max`가 50으로 돌아옴 | `{"ts": "2026-11-05T14:31:03.151+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}` |
| 23:31:13 | gateway | `POST /api/orders`에 마지막 503을 반환함. 장애 구간이 끝남 | `2026-11-05T14:31:13.397Z gw POST /api/orders 503 3015ms req=rec5498e idem=ik-58699` |

## 원인
payment-worker v2.14.0 배포 때 설정이 함께 올라갔고, 이 설정이 `db_pool_max`를 50에서 5로 줄였습니다. 이 때문에 DB 커넥션 풀이 고갈된 것으로 보입니다.

**전파 경로**
1. v2.14.0 배포로 `db_pool_max`가 5로 줄었습니다.
2. payment-worker의 커넥션 풀이 고갈됐습니다(in_use=5, max=5, waiting 20건 이상).
3. 커넥션을 2500ms 안에 얻지 못해 acquire timeout이 247건 났습니다.
4. order-api가 payment-worker를 호출하다 3000ms 타임아웃으로 실패했습니다(229건).
5. gateway가 `POST /api/orders`에 503을 반환했습니다(229건).
6. 같은 원인으로 `GET /api/payments/status`도 503을 반환했습니다(18건). acquire timeout 247건은 이 두 수(229 + 18)를 더한 값과 같습니다.

**이 판단을 뒷받침하는 점**
- 첫 풀 고갈 경고가 배포 약 69초 뒤인 23:09:40에 나왔습니다.
- 23:31:03에 롤백으로 `db_pool_max`가 50으로 돌아왔고, 바로 뒤인 23:31:12~13에 에러가 멈췄습니다.
- 풀 고갈 경고 로그에 in_use=5, max=5가 그대로 찍혀 있습니다.

**한계**
롤백 때 v2.14.0의 다른 변경도 함께 되돌려졌습니다. 그래서 롤백 결과만으로는 pool 설정 하나만 원인이라고 떼어 낼 수 없습니다. 그래도 위 로그를 보면 pool 축소가 가장 유력합니다.

**원인에서 뺀 후보**
- **order-api 로그 로테이션(22:00)**: 설정 변경이 없었고, 장애 시작보다 1시간 넘게 앞섭니다.
- **order-api 배치의 `UPDATE coupons ...` slow query**
  - 장애보다 4분 먼저 시작해 23:19:31에 끝났습니다. 반면 장애는 23:31까지 이어졌고, 롤백 시점에 맞춰 멈췄습니다.
  - 실패가 난 곳도 payment-worker의 커넥션 풀이라, 시간과 위치가 모두 맞지 않습니다.
  - 다만 두 서비스가 같은 DB를 쓰는지는 확인되지 않았습니다. 그래서 영향이 전혀 없었다고 단정할 수는 없습니다.
- **22:00 payment-worker `config loaded`(v2.13.2, `db_pool_max`=50)**: 원인이 아니라 정상 상태의 기준값입니다.
- **order-api payment 호출 타임아웃, gateway `POST /api/orders` 503, gateway `GET /api/payments/status` 503**: 모두 원인이 아니라 풀 고갈 뒤에 나타난 증상입니다.

## 근거 로그
```
{"ts": "2026-11-05T13:00:02.118+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}
{"ts": "2026-11-05T14:08:17.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy started", "version": "v2.14.0", "by": "ci"}
{"ts": "2026-11-05T14:08:31.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy finished", "version": "v2.14.0"}
{"ts": "2026-11-05T14:08:31.844+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.14.0", "db_pool_max": 5}
{"ts": "2026-11-05T14:09:40.000+00:00", "level": "warn", "svc": "payment-worker", "msg": "db pool exhausted", "in_use": 5, "max": 5, "waiting": 23}
{"ts": "2026-11-05T14:09:48.434+00:00", "level": "error", "svc": "payment-worker", "msg": "acquire connection timeout after 2500ms", "payment_id": "P-770537", "waiting": 21}
2026-11-05 23:09:48,932 ERROR [http-17] req=r5522591 payment call failed: timeout after 3000ms (payment-worker)
2026-11-05T14:09:48.943Z gw POST /api/orders 503 3021ms req=r5522591 idem=ik-58537
2026-11-05T14:09:55.781Z gw GET /api/payments/status 503 2528ms req=r8f1fcef idem=-
{"ts": "2026-11-05T14:30:12.880+00:00", "level": "info", "svc": "payment-worker", "msg": "rollback requested", "target": "v2.13.2", "by": "oncall"}
{"ts": "2026-11-05T14:31:02.551+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy finished", "version": "v2.13.2"}
{"ts": "2026-11-05T14:31:03.151+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}
2026-11-05T14:31:13.397Z gw POST /api/orders 503 3015ms req=rec5498e idem=ik-58699
```

## 재발 방지
- v2.14.0을 다시 배포하기 전에 `db_pool_max`가 왜 5로 바뀌었는지 확인합니다. 의도한 값이 아니면 고칩니다.
- 배포에 섞인 설정 변경, 특히 커넥션 풀 크기 같은 용량 관련 값은 diff를 따로 리뷰하도록 합니다. 하한을 검증하는 단계도 넣습니다.
- payment-worker에서 `db pool exhausted` 경고가 나오면 바로 알림이 오게 합니다. 이번에는 첫 경고(23:09:40)부터 롤백 요청(23:30:12)까지 약 20분 걸렸습니다.
- 배포 직후 풀 고갈이나 5xx가 늘면 자동으로 멈추거나 롤백하는 canary 단계를 도입할지 검토합니다.
- order-api의 coupons 배치가 payment-worker와 같은 DB를 쓰는지 확인해서, 이 배치가 영향을 줬을 가능성을 정리합니다.
- pool 설정 하나만 바꾼 v2.14.0을 스테이징에서 재현해서, 원인이 pool 축소 하나뿐인지 확인합니다.
