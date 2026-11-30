# 장애 보고서 초안

## 요약
2026-11-05 23:09:48 ~ 23:31:13 (KST)에 `POST /api/orders` 요청이 503으로 229건 실패했고, 영향받은 주문 시도는 138건이다.
23:08 KST에 payment-worker v2.14.0이 배포되면서 `db_pool_max`가 50에서 5로 줄었고, 이 때문에 DB 커넥션 풀이 고갈된 것이 원인으로 보인다.
v2.13.2로 롤백하자 풀 크기가 50으로 돌아왔고(23:31:03), 마지막 실패는 23:31:13이었다.

## 영향
- 실패 응답 수: 229건
- 영향받은 주문 시도: 138건
- 장애 구간: 2026-11-05 23:09:48 ~ 23:31:13 (KST)
- 참고: 장애 구간 밖에서도 같은 실패가 1건 있었다. 위 수치에는 넣지 않았다.

## 타임라인
| 시각(KST) | 서비스 | 일어난 일 | 근거 로그 |
|---|---|---|---|
| 22:00:02 | payment-worker | 기존 v2.13.2가 `db_pool_max=50`으로 설정을 불러왔다(평소 기준값) | `{"ts": "2026-11-05T13:00:02.118+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}` |
| 23:08:17 | payment-worker | CI가 v2.14.0 배포를 시작했다 | `{"ts": "2026-11-05T14:08:17.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy started", "version": "v2.14.0", "by": "ci"}` |
| 23:08:31 | payment-worker | v2.14.0 배포가 끝났다 | `{"ts": "2026-11-05T14:08:31.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy finished", "version": "v2.14.0"}` |
| 23:08:31 | payment-worker | v2.14.0이 `db_pool_max=5`로 설정을 불러왔다(50 → 5) | `{"ts": "2026-11-05T14:08:31.844+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.14.0", "db_pool_max": 5}` |
| 23:09:40 | payment-worker | DB 풀이 고갈됐다. 커넥션 5개가 모두 사용 중이고 23개가 대기했다 | `{"ts": "2026-11-05T14:09:40.000+00:00", "level": "warn", "svc": "payment-worker", "msg": "db pool exhausted", "in_use": 5, "max": 5, "waiting": 23}` |
| 23:09:48 | payment-worker | 2500ms 안에 커넥션을 얻지 못해 타임아웃이 났다(P-770537) | `{"ts": "2026-11-05T14:09:48.434+00:00", "level": "error", "svc": "payment-worker", "msg": "acquire connection timeout after 2500ms", "payment_id": "P-770537", "waiting": 21}` |
| 23:09:48 | order-api | payment-worker 호출이 3000ms 타임아웃으로 실패했다(req=r5522591) | `2026-11-05 23:09:48,932 ERROR [http-17] req=r5522591 payment call failed: timeout after 3000ms (payment-worker)` |
| 23:09:48 | gateway | `POST /api/orders`가 3021ms 만에 503을 응답했다. 장애 구간의 첫 실패 응답이다 | `2026-11-05T14:09:48.943Z gw POST /api/orders 503 3021ms req=r5522591 idem=ik-58537` |
| 23:09:55 | gateway | 결제 상태 조회 `GET /api/payments/status`가 2528ms 만에 503을 응답했다(order-api를 거치지 않는 경로) | `2026-11-05T14:09:55.781Z gw GET /api/payments/status 503 2528ms req=r8f1fcef idem=-` |
| 23:30:12 | payment-worker | 온콜이 v2.13.2로 롤백을 요청했다 | `{"ts": "2026-11-05T14:30:12.880+00:00", "level": "info", "svc": "payment-worker", "msg": "rollback requested", "target": "v2.13.2", "by": "oncall"}` |
| 23:31:02 | payment-worker | v2.13.2 롤백 배포가 끝났다 | `{"ts": "2026-11-05T14:31:02.551+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy finished", "version": "v2.13.2"}` |
| 23:31:03 | payment-worker | v2.13.2가 `db_pool_max=50`으로 설정을 불러왔다(풀 크기 복구) | `{"ts": "2026-11-05T14:31:03.151+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}` |
| 23:31:13 | gateway | `POST /api/orders`가 3015ms 만에 503을 응답했다. 장애 구간의 마지막 실패 응답이다 | `2026-11-05T14:31:13.397Z gw POST /api/orders 503 3015ms req=rec5498e idem=ik-58699` |

## 원인
23:08 KST에 payment-worker v2.14.0이 배포되면서 `db_pool_max`가 50에서 5로 줄었고, 이 때문에 DB 커넥션 풀이 고갈된 것이 원인으로 보인다.

장애는 다음 순서로 번졌다.
1. v2.14.0 배포로 `db_pool_max=5`가 적용됐다(23:08:31).
2. 커넥션 5개가 모두 사용 중이고 대기가 21~23개까지 쌓이는 db pool exhausted가 일어났다(23:09:40~).
3. payment-worker가 2500ms 안에 커넥션을 얻지 못하는 acquire connection timeout이 247건 났다.
4. order-api가 결제 호출을 3000ms에 끊었다(payment call failed: timeout after 3000ms, 229건).
5. gateway가 `POST /api/orders`에 약 3021ms 만에 503을 응답했다(229건).
6. 결제 상태 조회 `GET /api/payments/status`는 order-api를 거치지 않고 약 2528ms 만에 바로 503이 났다(18건). acquire timeout 247건은 229 + 18과 수치가 일치한다.

장애의 시작과 끝이 모두 이 변경과 맞아떨어진다. 첫 장애는 배포 1분 17초 뒤에 났고, 마지막 장애는 롤백으로 풀이 50으로 돌아온 23:31:03 직후인 23:31:13이었다.

확인되지 않은 부분은 다음과 같다.
- 풀 크기 변경이 v2.14.0 배포에서 유일한 원인인지는 확인할 수 없다. 주어진 근거에는 config 값만 있고 v2.14.0의 다른 변경 내용은 없기 때문이다.
- 풀이 복구된 23:31:03 뒤인 23:31:13에도 실패 응답이 1건 나왔다. 그 이유는 주어진 로그로 설명되지 않는다.
- 장애 구간 밖에서 나온 같은 실패 1건의 원인도 확인되지 않았다.

원인에서 제외한 항목은 다음과 같다.
- **C1**: 22:00 order-api 로그 로테이션이다. 버전이나 설정 변경이 없고, 장애 시작보다 1시간 이상 앞선다.
- **C2**: 원인이 아니라 기준값이다. 22:00 기존 v2.13.2의 `db_pool_max=50`이 평소 설정이었고, 이 상태에서는 장애가 없었다.
- **C3**: order-api 배치의 coupons UPDATE 지연이다. 장애보다 4분 먼저 시작해 23:19:31에 끝났지만 장애는 23:31까지 이어졌고, 종료 시점은 롤백 완료와만 맞는다. 고갈된 것도 payment-worker 자체 풀(max 5)이라 직접적인 원인으로 보기 어렵다. 다만 같은 DB를 써서 부하를 더했을 가능성은 주어진 후보만으로 배제할 수 없다.

## 근거 로그
```
{"ts": "2026-11-05T13:00:02.118+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}
{"ts": "2026-11-05T14:08:17.204+00:00", "level": "info", "svc": "payment-worker", "msg": "deploy started", "version": "v2.14.0", "by": "ci"}
{"ts": "2026-11-05T14:08:31.844+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.14.0", "db_pool_max": 5}
{"ts": "2026-11-05T14:09:40.000+00:00", "level": "warn", "svc": "payment-worker", "msg": "db pool exhausted", "in_use": 5, "max": 5, "waiting": 23}
{"ts": "2026-11-05T14:09:48.434+00:00", "level": "error", "svc": "payment-worker", "msg": "acquire connection timeout after 2500ms", "payment_id": "P-770537", "waiting": 21}
2026-11-05 23:09:48,932 ERROR [http-17] req=r5522591 payment call failed: timeout after 3000ms (payment-worker)
2026-11-05T14:09:48.943Z gw POST /api/orders 503 3021ms req=r5522591 idem=ik-58537
2026-11-05T14:09:55.781Z gw GET /api/payments/status 503 2528ms req=r8f1fcef idem=-
{"ts": "2026-11-05T14:30:12.880+00:00", "level": "info", "svc": "payment-worker", "msg": "rollback requested", "target": "v2.13.2", "by": "oncall"}
{"ts": "2026-11-05T14:31:03.151+00:00", "level": "info", "svc": "payment-worker", "msg": "config loaded", "version": "v2.13.2", "db_pool_max": 50}
2026-11-05T14:31:13.397Z gw POST /api/orders 503 3015ms req=rec5498e idem=ik-58699
```

## 재발 방지
아래는 제안이며, 아직 실행된 조치는 없다.
- v2.14.0에서 `db_pool_max`를 50에서 5로 바꾼 의도를 확인한다. 의도하지 않은 변경이었다면 설정 값을 바로잡는다.
- 배포 때 `db_pool_max` 같은 커넥션 풀 설정이 바뀌면 리뷰나 배포 게이트에서 걸리도록 한다.
- payment-worker의 `db pool exhausted`와 `acquire connection timeout`에 알림을 건다. 이번에는 장애가 난 23:09에서 롤백을 요청한 23:30까지 약 20분이 걸렸다.
- v2.14.0의 다른 변경 내용과 C3(coupons UPDATE 지연)가 같은 DB에 부하를 더했는지 추가로 확인한다.
- 풀이 복구된 뒤인 23:31:13에 나온 실패 1건과 장애 구간 밖의 같은 실패 1건의 원인을 확인한다.
