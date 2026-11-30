# MYKIS: Claude와 Codex가 토론해서 매매하는 KIS 자동매매

한국투자증권 KIS Open API 실전 계좌로 국내·미국 주식을 24시간 자동매매하고, 그 과정을 대시보드와 텔레그램으로 보여주는 서비스입니다.

## 한눈에 보기 (OREO)

- **의견(Opinion)**: 매매 판단은 사람이 정한 규칙이 아니라 두 AI의 토론으로 정합니다. 두 AI가 같은 종목, 같은 방향에 동의한 주문만 실행합니다.
- **이유(Reason)**: 한쪽 AI의 착각이나 과신이 그대로 주문이 되는 것을 막기 위해서입니다. 서로 근거를 반박하고 수정하는 과정에서 약한 주장은 걸러집니다.
- **예시(Example)**: Claude가 "삼성전자 50주 매수"를, Codex가 "관망"을 냈다면 2라운드에서 서로 반박합니다. Codex가 근거를 받아들여 "20주 매수"로 바꾸면 합의된 20주만 주문합니다. 끝까지 엇갈리면 관망합니다.
- **의견 재강조(Opinion)**: 그래서 이 시스템의 핵심은 "합의된 것만 실행"이며, 안전장치는 승인하신 대로 누적 손실 50% 자동정지와 비상정지 두 가지입니다.

## 동작 흐름

1. 1분마다 깨어나 장이 열린 시장(국내 09:00~15:20, 미국 정규장 09:30~15:50 뉴욕 시간)을 확인합니다.
2. 시장마다 `CYCLE_MINUTES`(기본 30분)마다 한 회차를 돌립니다.
3. 회차 순서: 잔고 확인 → 누적 손실 검사 → 두 AI가 살펴볼 종목 선정(웹 검색 사용) → KIS에서 현재가와 30일 종가 조회 → 1차 제안 → 반론 라운드(최대 `DEBATE_MAX_ROUNDS`) → 합의 주문만 검증 후 실행.
4. 주문 검증: 매도 먼저 처리, 매도 수량은 보유 수량까지, 매수 금액은 현금까지로 자동 조정합니다. 국내는 시장가, 미국은 현재가 기준 0.5% 여유를 둔 지정가입니다.
5. 장이 닫혀 있을 때는 10분마다 자산만 기록합니다.

## 안전장치

| 장치 | 동작 |
|---|---|
| 누적 손실 자동정지 | 총자산이 기준 자산의 50% 이하가 되면 새 주문을 모두 멈추고 텔레그램으로 알립니다. 기준 자산은 첫 실행 때 자산(또는 `INITIAL_EQUITY`)입니다. |
| 비상정지 | 대시보드 빨간 버튼 또는 텔레그램 `/stop`. 해제는 대시보드 "재개" 또는 `/resume`. |
| 모의 기록 모드 | `LIVE_TRADING=false`(기본값)이면 토론과 결정은 모두 하되 주문은 보내지 않고 "모의"로 기록합니다. |

하루 손실 한도와 종목당 비중 제한은 요청에 따라 넣지 않았습니다.

## 텔레그램

- 로그인: 대시보드에서 "로그인 코드 받기"를 누르면 등록된 텔레그램으로 6자리 코드가 옵니다(5분 유효, 5회 시도 제한). 등록된 채팅 주인만 로그인할 수 있습니다.
- 명령어: `/status` 자산과 수익률, `/stop` 비상정지, `/resume` 재개, `/run KR` 또는 `/run US` 즉시 토론, `/last` 최근 토론, `/help`.
- 알림: 서버 시작, 합의 주문, 자동정지, 오류.
- 봇은 `TELEGRAM_CHAT_ID`가 아닌 채팅의 명령은 무시합니다.

## 환경변수 (Render 화면에서만 입력, 채팅이나 코드에 절대 넣지 않기)

| 이름 | 설명 |
|---|---|
| `KIS_APP_KEY`, `KIS_APP_SECRET` | KIS Developers에서 발급한 실전 앱키 |
| `KIS_ACCOUNT` | 계좌번호 `12345678-01` 형식 |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | Claude 키와 모델 (기본 `claude-opus-5-5`) |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | Codex(OpenAI) 키와 모델 (기본 `gpt-5`, 원하는 최신 모델로 변경 가능) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | BotFather에서 만든 봇 토큰, 본인 채팅 ID |
| `SECRET_KEY` | 로그인 토큰 서명용. Render가 자동 생성 |
| `LIVE_TRADING` | `true`로 바꿔야 실제 주문이 나감 |
| `CYCLE_MINUTES`, `MARKETS`, `MAX_DRAWDOWN`, `DEBATE_MAX_ROUNDS`, `AI_WEB_SEARCH`, `INITIAL_EQUITY` | 운용 설정 |

## Render 배포

1. 이 저장소를 GitHub에 올립니다.
2. Render에서 New → Blueprint → 저장소 선택. `render.yaml`이 웹 서비스(starter, 싱가포르)와 Postgres를 함께 만듭니다.
3. `sync: false` 항목(키들)을 Render 화면에서 입력합니다.
4. 배포 후 텔레그램에 시작 알림이 오면 대시보드에 로그인합니다.
5. 모의 모드로 며칠 토론 결과를 본 뒤, 확인하고 `LIVE_TRADING=true`로 바꾸면 실전 주문이 시작됩니다.

주의: 무료 플랜은 잠들기 때문에 24시간 매매가 안 됩니다. 서버는 반드시 1개 프로세스(`--workers 1`)로 실행해야 매매 루프가 중복되지 않습니다.

## 로컬 실행

```bash
cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q             # 테스트
.venv/bin/uvicorn app.main:app --port 8000 # 서버
cd ../frontend && npm install && npm run dev # 대시보드 (http://localhost:5173)
```

## 구조

```
backend/app/
  config.py    환경변수
  db.py        저장소 (자산 기록, 토론, 주문, 상태값)
  kis.py       KIS API (국내·미국 잔고, 시세, 일봉, 주문)
  ai.py        Claude·Codex 토론 엔진과 합의 규칙
  trader.py    24시간 매매 루프, 주문 검증과 실행
  risk.py      누적 손실 자동정지, 비상정지
  markets.py   장 운영 시간
  telegram.py  텔레그램 봇
  auth.py      텔레그램 인증 로그인
  main.py      웹 API, 실시간 스트림, 대시보드 제공
frontend/src/  React 대시보드
render.yaml    Render 배포 설정
```

## 알려진 한계

- 공휴일 달력은 따로 없습니다. 휴장일에는 KIS가 오류를 돌려주고 해당 회차는 건너뜁니다.
- 주문은 "접수"까지 기록합니다. 체결 여부는 다음 회차 잔고에 반영됩니다.
- 계좌에 입출금이 생기면 누적 수익률 기준이 틀어집니다. 이때는 `INITIAL_EQUITY`를 새로 맞춰 주세요.
