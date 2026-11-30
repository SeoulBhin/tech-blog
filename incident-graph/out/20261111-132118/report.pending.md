# 장애 보고서 초안

## 요약
2026-11-05 23:09:48 ~ 23:31:13 (KST)에 gateway의 `POST /api/orders` 응답 중 229건이 503 또는 504로 실패했습니다. 영향받은 주문 시도는 138건입니다.
23:08:31에 payment-worker v2.14.0이 배포되면서 db_pool_max가 50에서 5로 줄었고, 이 때문에 DB 커넥션 풀이 바닥났을 가능성이 높습니다.
v2.13.2로 롤백해 pool 50이 복구됐고(23:31:03), 약 10초 뒤 실패가 멈췄습니다.

## 영향
- 실패 응답 수: 229건
- 영향받은 주문 시도: 138건
- 장애 구간: 2026-11-05 23:09:48 ~ 23:31:13 (KST)
- 장애 구간 밖에서도 같은 형태의 실패가 1건 있었습니다. 이 건은 위 집계에 넣지 않았습니다.

## 타임라인
| 시각(KST) | 서비스 | 일어난 일 | 근거 로그 |
|---|---|---|---|
| 22:00:02 | payment-worker | v2.13.2 설정 로드, db_pool_max 50 (평소 상태) | `{"ts": "2026-11-05T13:00:02.118+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}` |
| 23:08:17 | payment-worker | CI가 v2.14.0 배포 시작 | `{"ts": "2026-11-05T14:08:17.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy started", "version": "v2.14.0", "by": "ci"}` |
| 23:08:31 | payment-worker | v2.14.0 배포 완료 | `{"ts": "2026-11-05T14:08:31.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy finished", "version": "v2.14.0"}` |
| 23:08:31 | payment-worker | v2.14.0 설정 로드, db_pool_max가 50에서 5로 줄어듦 | `{"ts": "2026-11-05T14:08:31.844+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.14.0", "db_pool_max": 5}` |
| 23:09:40 | payment-worker | DB 풀 고갈 경고: 5개 모두 사용 중, 23건 대기 | `{"ts": "2026-11-05T14:09:40.000+00:00", "level": "warn", "svc": "payment-worker", "msg": "db pool exhausted", "in_use": 5, "max": 5, "waiting": 23}` |
| 23:09:48 | payment-worker | 커넥션 획득 2500ms 타임아웃 에러 시작 (P-770537, 21건 대기) | `{"ts": "2026-11-05T14:09:48.434+00:00", "level": "error", "svc": "payment-worker", "msg": "acquire connection timeout after 2500ms", "payment_id": "P-770537", "waiting": 21}` |
| 23:09:48 | order-api | payment-worker 호출이 3000ms에서 타임아웃 (req=r5522591) | `2026-11-05 23:09:48,932 ERROR [http-17] req=r5522591 payment call failed: timeout after 3000ms (payment-worker)` |
| 23:09:48 | gateway | 첫 `POST /api/orders` 503 응답, 장애 구간 시작 | `2026-11-05T14:09:48.943Z gw POST /api/orders 503 3021ms req=r5522591 idem=ik-58537` |
| 23:09:55 | gateway | 결제 상태 조회 `GET /api/payments/status`도 503 응답 (실패 응답 수에는 넣지 않음) | `2026-11-05T14:09:55.781Z gw GET /api/payments/status 503 2528ms req=r8f1fcef idem=-` |
| 23:30:12 | payment-worker | oncall이 v2.13.2로 롤백 요청 | `{"ts": "2026-11-05T14:30:12.880+00:00", "level": "info", "svc": "payment-worker", "msg": "rollback requested", "target": "v2.13.2", "by": "oncall"}` |
| 23:31:02 | payment-worker | v2.13.2 롤백 배포 완료 | `{"ts": "2026-11-05T14:31:02.551+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy finished", "version": "v2.13.2"}` |
| 23:31:03 | payment-worker | v2.13.2 설정 로드, db_pool_max 50 복구 | `{"ts": "2026-11-05T14:31:03.151+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}` |
| 23:31:13 | gateway | 마지막 `POST /api/orders` 503 응답, 장애 구간 끝 | `2026-11-05T14:31:13.397Z gw POST /api/orders 503 3015ms req=rec5498e idem=ik-58699` |

## 원인
23:08:31에 payment-worker v2.14.0이 배포되면서 db_pool_max가 50에서 5로 줄었습니다. 그 때문에 DB 커넥션 풀이 바닥났을 가능성이 높습니다. 다만 v2.14.0 안의 다른 코드 변경이 함께 영향을 줬는지는 이 로그만으로 따로 떼어 볼 수 없습니다.

장애가 이어진 순서:
1. v2.14.0 배포로 db_pool_max가 5가 됨 (23:08:31)
2. payment-worker 풀 고갈: 5개 모두 사용 중이고 21~23건이 대기 (23:09:40~)
3. payment-worker에서 `acquire connection timeout after 2500ms` 에러 발생 (23:09:48~)
4. order-api의 payment-worker 호출이 3000ms에서 타임아웃
5. gateway가 `POST /api/orders`에 503 응답. 결제 상태 조회 `GET /api/payments/status`도 503
6. 롤백으로 pool 50이 복구된 뒤(23:31:03) 약 10초 후 실패가 멈춤 (마지막 실패 23:31:13)

원인에서 제외한 것:
- 22:00 order-api 로그 회전: 설정 변경이 아니라 로그 회전일 뿐입니다. 장애 시작 70분 전에 있었고, 그 사이에는 이상이 없었습니다.
- order-api의 coupons 배치 slow query (23:05:21 ~ 23:19:31): 장애 시작(23:09:48)은 이 쿼리가 아니라 payment-worker 배포 직후와 맞고, 쿼리가 끝난 뒤에도 장애는 23:31까지 계속됐습니다. 실패한 지점도 order-api DB가 아니라 payment-worker의 커넥션 획득 단계입니다.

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
- v2.14.0에서 db_pool_max가 5로 바뀐 경위를 확인하고 의도한 값으로 바로잡습니다. 그다음 v2.14.0을 다시 배포하기 전에 다른 코드 변경도 영향을 줬는지 따로 확인합니다.
- 배포 파이프라인에 db_pool_max 같은 주요 설정값의 diff 검토와 하한 검증을 넣습니다.
- payment-worker의 `db pool exhausted` 경고와 `acquire connection timeout` 에러에 알림을 걸어 배포 직후 바로 알아챌 수 있게 합니다.
- 배포 직후 gateway의 `POST /api/orders` 503 비율이 오르면 자동으로 롤백하거나 배포를 멈추는 장치를 검토합니다.
