# 장애 보고서 초안

## 요약
2026-11-05 23:09:48 ~ 23:31:13 (KST)에 `POST /api/orders` 요청이 gateway에서 503으로 실패했습니다. 실패 응답은 229건, 영향받은 주문 시도는 138건입니다.
가장 유력한 원인은 23:08:17~23:08:31에 배포된 payment-worker v2.14.0입니다. 이 버전에서 `db_pool_max`가 50에서 5로 줄었고, 그 결과 DB 커넥션 풀이 고갈되었습니다.
23:30:12에 v2.13.2로 롤백을 요청했고, 23:31:03에 `db_pool_max` 50이 다시 적용되었습니다. 그 직후인 23:31:13의 응답이 장애 구간의 마지막 실패입니다.

## 영향
- 실패 응답 수: 229건
- 영향받은 주문 시도: 138건
- 장애 구간: 2026-11-05 23:09:48 ~ 23:31:13 (KST)
- 장애 구간 밖에서도 같은 형태의 실패가 1건 있었으며, 위 집계에는 포함하지 않았습니다.

## 타임라인
| 시각(KST) | 서비스 | 일어난 일 | 근거 로그 |
|---|---|---|---|
| 22:00:02 | payment-worker | v2.13.2 설정을 읽음(`db_pool_max` 50). 정상 기준선 | `{"ts": "2026-11-05T13:00:02.118+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}` |
| 23:08:17 | payment-worker | ci가 v2.14.0 배포를 시작함 | `{"ts": "2026-11-05T14:08:17.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy started", "version": "v2.14.0", "by": "ci"}` |
| 23:08:31 | payment-worker | v2.14.0 배포가 끝남 | `{"ts": "2026-11-05T14:08:31.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy finished", "version": "v2.14.0"}` |
| 23:08:31 | payment-worker | v2.14.0 설정을 읽음. `db_pool_max`가 50에서 5로 줄어듦 | `{"ts": "2026-11-05T14:08:31.844+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.14.0", "db_pool_max": 5}` |
| 23:09:40 | payment-worker | DB 커넥션 풀이 고갈됨(in_use 5/5, waiting 23) | `{"ts": "2026-11-05T14:09:40.000+00:00", "level": "warn", "svc": "payment-worker", "msg": "db pool exhausted", "in_use": 5, "max": 5, "waiting": 23}` |
| 23:09:48 | payment-worker | 커넥션 획득이 2500ms 만에 타임아웃남(P-770537) | `{"ts": "2026-11-05T14:09:48.434+00:00", "level": "error", "svc": "payment-worker", "msg": "acquire connection timeout after 2500ms", "payment_id": "P-770537", "waiting": 21}` |
| 23:09:48 | order-api | payment-worker 호출이 3000ms 만에 타임아웃으로 실패함(req=r5522591) | `2026-11-05 23:09:48,932 ERROR [http-17] req=r5522591 payment call failed: timeout after 3000ms (payment-worker)` |
| 23:09:48 | gateway | `POST /api/orders`가 3021ms 만에 503을 반환함. 장애 구간의 첫 실패 응답 | `2026-11-05T14:09:48.943Z gw POST /api/orders 503 3021ms req=r5522591 idem=ik-58537` |
| 23:09:55 | gateway | `GET /api/payments/status`도 2528ms 만에 503을 반환함. 같은 원인에서 나온 증상 | `2026-11-05T14:09:55.781Z gw GET /api/payments/status 503 2528ms req=r8f1fcef idem=-` |
| 23:30:12 | payment-worker | oncall이 v2.13.2로 롤백을 요청함 | `{"ts": "2026-11-05T14:30:12.880+00:00", "level": "info", "svc": "payment-worker", "msg": "rollback requested", "target": "v2.13.2", "by": "oncall"}` |
| 23:31:02 | payment-worker | v2.13.2 롤백 배포가 끝남 | `{"ts": "2026-11-05T14:31:02.551+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy finished", "version": "v2.13.2"}` |
| 23:31:03 | payment-worker | v2.13.2 설정을 읽음. `db_pool_max`가 50으로 복구됨 | `{"ts": "2026-11-05T14:31:03.151+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}` |
| 23:31:13 | gateway | `POST /api/orders`가 3015ms 만에 503을 반환함. 장애 구간의 마지막 실패 응답 | `2026-11-05T14:31:13.397Z gw POST /api/orders 503 3015ms req=rec5498e idem=ik-58699` |

## 원인
**가장 유력한 원인:** 23:08:17~23:08:31에 배포된 payment-worker v2.14.0의 설정입니다. 22:00:02 정상 기준선의 `db_pool_max`는 50이었는데, v2.14.0에서 5로 줄었습니다.

**전파 경로:**
1. 23:08:31에 v2.14.0 설정이 적용되었습니다(`db_pool_max` 5).
2. 약 70초 뒤인 23:09:40에 DB 커넥션 풀이 고갈되었습니다(in_use 5/5, waiting 23).
3. payment-worker의 커넥션 획득이 2500ms 만에 타임아웃났습니다.
4. order-api의 payment-worker 호출이 3000ms 타임아웃으로 실패했습니다.
5. gateway가 `POST /api/orders`에 약 3021ms 만에 503을 반환했습니다. `GET /api/payments/status`도 약 2528ms 만에 503을 받았는데, 풀 획득 타임아웃 2500ms와 맞는 같은 증상입니다.
6. 23:31:02에 롤백이 끝났고, 23:31:03에 `db_pool_max` 50이 다시 적용되었습니다. 그 뒤 23:31:13을 마지막으로 실패가 멈췄습니다.

**아직 판단하지 못한 점:**
- 롤백은 설정값만이 아니라 버전 전체를 되돌렸습니다. 그래서 원인이 `db_pool_max` 값인지 v2.14.0의 다른 변경인지는 지금 근거만으로 완전히 가를 수 없습니다.
- order-api의 coupons 테이블 slow query(`UPDATE coupons SET synced_at=? WHERE id BETWEEN ? AND ?`)는 장애 시작 전에 시작해 23:19:31에 끝났습니다. 장애는 그 뒤로도 23:31:13까지 이어졌습니다. 또 실패 지점은 payment-worker의 커넥션 획득 타임아웃이고, 종료 시점은 롤백과 맞습니다. 따라서 주원인으로 보지 않습니다. 다만 일부 기여했을 가능성은 완전히 배제할 수 없습니다.

**원인에서 제외한 것:**
- 22:00 order-api 로그 로테이션: 버전이나 설정 변화를 보여 주지 않고, 장애 시작보다 약 70분 앞섭니다.
- order-api 타임아웃, gateway 503: 원인이 아니라 payment-worker 장애가 하류에서 드러난 결과입니다. 구간 밖에서 나온 503 1건도 같은 형태입니다.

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
- **원인 확정:** v2.14.0에 `db_pool_max` 50만 적용해 검증 환경에서 다시 돌려 봅니다. 원인이 설정값인지 코드 변경인지 가립니다.
- **설정 변경 검토:** `db_pool_max` 같은 커넥션 풀 설정이 바뀌면 배포 전 리뷰에서 반드시 확인하는 항목으로 둡니다.
- **알림:** payment-worker의 `db pool exhausted` 경고와 커넥션 획득 타임아웃에 알림을 겁니다. 배포 직후 이상을 바로 알아차리기 위해서입니다.
- **배포 방식:** payment-worker 배포에 단계적 배포(canary)를 적용합니다. 지표가 나빠지면 자동으로 롤백하는 조건도 함께 둡니다.
- **추가 확인:** coupons slow query가 장애에 기여했는지 따로 확인합니다.
- **구간 밖 실패 1건:** 같은 형태의 503이 장애 구간 밖에서 나온 이유를 따로 확인합니다.
