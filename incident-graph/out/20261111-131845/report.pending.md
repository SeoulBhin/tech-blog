# 장애 보고서 초안

## 요약
2026-11-05 23:09:48 ~ 23:31:13 (KST) 동안 gateway의 `POST /api/orders` 요청이 503으로 실패했다. 실패 응답은 229건이고, 영향받은 주문 시도는 138건이다.
가장 유력한 원인은 payment-worker v2.14.0 배포(23:08:31) 때 `db_pool_max`가 50에서 5로 줄어 DB 커넥션 풀이 고갈된 것이다.
23:31:03에 v2.13.2로 롤백되어 pool 50이 돌아온 뒤, 23:31:13 이후로는 에러가 나지 않았다.

## 영향
- 실패 응답 수: 229건
- 영향받은 주문 시도: 138건
- 장애 구간: 2026-11-05 23:09:48 ~ 23:31:13 (KST)
- 장애 구간 밖에서 같은 실패가 1건 더 있었다. 위 집계에는 넣지 않았다.

## 타임라인
| 시각(KST) | 서비스 | 일어난 일 | 근거 로그 |
|---|---|---|---|
| 22:00:02 | payment-worker | v2.13.2 설정을 불러왔다. db_pool_max=50이며, 정상 상태의 기준값이다 | `{"ts": "2026-11-05T13:00:02.118+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}` |
| 23:08:17 | payment-worker | CI가 v2.14.0 배포를 시작했다 | `{"ts": "2026-11-05T14:08:17.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy started", "version": "v2.14.0", "by": "ci"}` |
| 23:08:31 | payment-worker | v2.14.0 배포가 끝났다 | `{"ts": "2026-11-05T14:08:31.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy finished", "version": "v2.14.0"}` |
| 23:08:31 | payment-worker | v2.14.0 설정을 불러왔다. db_pool_max가 50에서 5로 줄었다 | `{"ts": "2026-11-05T14:08:31.844+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.14.0", "db_pool_max": 5}` |
| 23:09:40 | payment-worker | DB 풀이 고갈됐다(in_use 5/5, 대기 23건) | `{"ts": "2026-11-05T14:09:40.000+00:00", "level": "warn", "svc": "payment-worker", "msg": "db pool exhausted", "in_use": 5, "max": 5, "waiting": 23}` |
| 23:09:48 | payment-worker | 커넥션 획득이 2500ms에서 타임아웃 났다 | `{"ts": "2026-11-05T14:09:48.434+00:00", "level": "error", "svc": "payment-worker", "msg": "acquire connection timeout after 2500ms", "payment_id": "P-770537", "waiting": 21}` |
| 23:09:48 | order-api | payment-worker 결제 호출이 3000ms에서 타임아웃 났다 | `2026-11-05 23:09:48,932 ERROR [http-17] req=r5522591 payment call failed: timeout after 3000ms (payment-worker)` |
| 23:09:48 | gateway | `POST /api/orders`가 처음으로 503을 응답했다(장애 시작, 같은 req=r5522591) | `2026-11-05T14:09:48.943Z gw POST /api/orders 503 3021ms req=r5522591 idem=ik-58537` |
| 23:09:55 | gateway | `GET /api/payments/status`도 503을 응답했다(같은 풀 고갈의 다른 증상, 실패 응답 수 집계 대상 아님) | `2026-11-05T14:09:55.781Z gw GET /api/payments/status 503 2528ms req=r8f1fcef idem=-` |
| 23:30:12 | payment-worker | oncall이 v2.13.2로 롤백을 요청했다 | `{"ts": "2026-11-05T14:30:12.880+00:00", "level": "info", "svc": "payment-worker", "msg": "rollback requested", "target": "v2.13.2", "by": "oncall"}` |
| 23:31:02 | payment-worker | v2.13.2 롤백 배포가 끝났다 | `{"ts": "2026-11-05T14:31:02.551+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy finished", "version": "v2.13.2"}` |
| 23:31:03 | payment-worker | v2.13.2 설정을 불러왔다. db_pool_max가 50으로 돌아왔다 | `{"ts": "2026-11-05T14:31:03.151+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}` |
| 23:31:13 | gateway | `POST /api/orders`의 마지막 503 응답이다(장애 종료). 이후 에러가 그쳤다 | `2026-11-05T14:31:13.397Z gw POST /api/orders 503 3015ms req=rec5498e idem=ik-58699` |

## 원인
**가설(가장 유력):** payment-worker v2.14.0 배포(23:08:31) 때 함께 올라간 설정에서 `db_pool_max`가 50에서 5로 줄었다. 시간 순서와 롤백 뒤 회복이 이 추정을 뒷받침한다. 다만 5라는 값이 의도된 변경이었는지는 아직 알 수 없다.

**전파 경로:**
1. v2.14.0 배포로 `db_pool_max=5`가 적용됐다(23:08:31).
2. 약 70초 뒤 DB 풀이 바닥났다. in_use 5/5, 대기 20여 건이었다(23:09:40).
3. payment-worker의 커넥션 획득이 2500ms에서 타임아웃 났다.
4. order-api의 결제 호출이 3000ms에서 타임아웃 났다.
5. gateway가 `POST /api/orders`에 503을 응답했다(23:09:48 ~ 23:31:13).
6. 23:31:03에 v2.13.2로 롤백되어 pool 50이 돌아왔다. 마지막 에러는 23:31:13이었고, 이후 에러가 그쳤다.

**배제하거나 원인이 아니라고 본 후보:**
- **C1:** 22:00 order-api 로그 회전일 뿐이다. 설정·버전 변화가 없고, 장애 시작보다 1시간 넘게 앞선다.
- **C2:** 22:00 시점 설정(v2.13.2, db_pool_max=50)으로, 정상 상태의 기준값이다. 장애를 일으킨 것이 아니라 50에서 5로 줄었다는 비교 근거로만 쓴다.
- **C3:** order-api 배치의 coupons 테이블 slow query다. 23:05:21에 시작해 23:19:31에 끝났는데, 에러는 23:31까지 이어졌다. 그래서 장애 구간과 시간이 맞지 않는다. 에러 모양도 payment-worker 풀 고갈과 이어지지 않는다. 다만 부하에 기여했을 가능성까지 완전히 배제할 근거는 없다.
- **C9:** 원인이 아니라 결과다. order-api가 payment-worker 응답을 3000ms 동안 기다리다 타임아웃 났다. 건수 229가 실패 응답 수와 같다.
- **C10:** 원인이 아니라 최종 증상이다. gateway 503은 order-api 실패를 그대로 전달한 것이다(같은 req=r5522591, 229건).
- **C11:** 원인이 아니라 같은 풀 고갈의 다른 증상이다. 응답 시간 약 2528ms가 2500ms 획득 타임아웃과 맞는다. C8의 247건은 C9의 229건과 C11의 18건을 더한 수와 같다.

## 근거 로그
```
{"ts": "2026-11-05T13:00:02.118+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}
{"ts": "2026-11-05T14:08:31.844+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.14.0", "db_pool_max": 5}
{"ts": "2026-11-05T14:09:40.000+00:00", "level": "warn", "svc": "payment-worker", "msg": "db pool exhausted", "in_use": 5, "max": 5, "waiting": 23}
{"ts": "2026-11-05T14:09:48.434+00:00", "level": "error", "svc": "payment-worker", "msg": "acquire connection timeout after 2500ms", "payment_id": "P-770537", "waiting": 21}
2026-11-05 23:09:48,932 ERROR [http-17] req=r5522591 payment call failed: timeout after 3000ms (payment-worker)
2026-11-05T14:09:48.943Z gw POST /api/orders 503 3021ms req=r5522591 idem=ik-58537
2026-11-05T14:09:55.781Z gw GET /api/payments/status 503 2528ms req=r8f1fcef idem=-
{"ts": "2026-11-05T14:31:03.151+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}
2026-11-05T14:31:13.397Z gw POST /api/orders 503 3015ms req=rec5498e idem=ik-58699
```

## 재발 방지
- v2.14.0의 `db_pool_max` 50→5 변경이 의도된 것인지, 어떤 경로로 들어갔는지 확인한다. 이 항목은 확인이 필요하다.
- 배포 전 검토 단계에서 설정값 diff를 확인하고, 커넥션 풀 크기처럼 중요한 값이 크게 줄면 걸러내도록 한다.
- payment-worker의 `db pool exhausted` 경고에 알림을 연결해, 롤백 판단을 더 빨리 할 수 있게 한다.
- C3 coupons slow query가 부하에 기여했는지 따로 확인한다.
- 장애 구간 밖에서 나온 같은 실패 1건의 원인을 따로 확인한다.
