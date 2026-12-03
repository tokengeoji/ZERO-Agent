# 보상형 홍보 작성과 게시

ZERO는 웹에서 보상 공고를 찾아 원문 URL과 조건을 검토한다. 홍보 조건을 확인하면 해당 기능을 실제로 검증하고 원본 문안을 준비한다. 게시 상태는 모집처의 심사, 지급 승인, 입금과 별도로 확인한다. 허용된 채널·본인 계정과 실제 역할에 맞춰 한 건씩 게시한다.

## 채널 한 곳 연결

처음 한 번 플랫폼에서 봇을 발급하거나 공식 OAuth 화면에서 게시 권한을 승인한다. ZERO는 그 계정의 게시 전용 권한을 재사용한다. `get_promotion_connections`는 등록 방식과 게시 대상 별칭을 돌려주며, 제공처에 실제 로그인해서 검사하는 호출은 아니다.

### 암호화 저장

Linux·macOS에서 [age](https://github.com/FiloSottile/age)를 설치하고 ZERO 운영 터미널에서 실행한다. 아래 Telegram 예시에서 토큰은 화면에 보이지 않는 입력란에 입력한다. 다른 서비스는 플랫폼 이름을 바꾼다.

```bash
uv run --frozen python -m zero_agent.promotion_credentials init
uv run --frozen python -m zero_agent.promotion_credentials set telegram
uv run --frozen python -m zero_agent.promotion connections
```

암호화된 토큰은 `DATA_DIR/private/promotion-credentials`에 보관한다. 복호화 키 기본 위치는 사용자 홈의 `~/.config/zero-agent/promotion-vault/identity.agekey`다. 워커가 같은 데이터 폴더를 사용하게 하고, 별도 키 경로를 쓰는 서버는 `ZERO_PROMOTION_VAULT_IDENTITY`로 운영 계정만 읽을 수 있는 파일을 지정한다. 암호문과 키를 함께 공개 저장소에 넣으면 복호화할 수 있으므로 각각 보호한다. 실행 중인 운영 계정과 서버 접근 권한도 관리한다.

클라우드 비밀 설정에서 토큰을 운영 서버 환경변수에 주입하는 방식도 지원한다. 이 경우 주입된 토큰이 암호화 파일보다 우선한다. 플랫폼 로그인 암호, 브라우저 세션 쿠키, API 토큰은 채팅·Git·실행 명령줄에 넣지 않는다.

### 한 번 권한 받기

| 플랫폼 | 인증 설정 | 대상 설정 |
|---|---|---|
| Telegram | BotFather로 봇 생성 후 `set telegram` 또는 `ZERO_PROMOTION_TELEGRAM_BOT_TOKEN` | 봇에 게시 권한을 준 그룹·채널의 숫자 ID |
| Discord | 개발자 포털에서 봇 설치 후 `set discord` 또는 `ZERO_PROMOTION_DISCORD_BOT_TOKEN` | 봇이 `Send Messages` 권한을 받은 채널 ID |
| Slack | 앱에 `chat:write` 권한을 부여한 뒤 `set slack` 또는 `ZERO_PROMOTION_SLACK_BOT_TOKEN`. 토큰 회전을 쓰는 앱은 `set-oauth slack` | 앱이 초대된 채널 ID |
| X | 공식 앱의 사용자 OAuth 승인 후 `set-oauth x` 또는 `ZERO_PROMOTION_X_USER_TOKEN` | 인증한 본인 숫자 사용자 ID. 앱의 호출 조건·요금 확인 |
| Reddit | API 사용 승인과 사용자 OAuth 동의 후 `set-oauth reddit` 또는 `ZERO_PROMOTION_REDDIT_USER_TOKEN` | 홍보가 허용된 서브레딧 이름, `expected_username`과 플랫폼 형식의 `user_agent` |

X의 갱신 설정에는 `offline.access`와 게시 권한이 포함된 공식 OAuth 승인이 필요하다. Reddit은 `duration=permanent`로 발급한 사용자 갱신 토큰과 `identity`, `submit` 권한이 필요하다. Slack의 회전 토큰은 봇 앱의 client ID와 client secret을 사용한다. `set-oauth`는 플랫폼에서 발급받은 갱신 토큰을 숨김 입력으로 받는다. 저장한 뒤에는 남은 토큰 유효시간을 확인하고 필요할 때 자동 갱신한다. 플랫폼이 승인을 철회하거나 갱신이 불가능해진 경우 본인이 다시 승인한다. [Slack 토큰 회전](https://docs.slack.dev/authentication/using-token-rotation/) · [X OAuth](https://docs.x.com/fundamentals/authentication/oauth-2-0/authorization-code) · [Reddit OAuth](https://github.com/reddit-archive/reddit/wiki/OAuth2) · [Reddit API 사용 승인](https://support.reddithelp.com/hc/en-us/articles/42728983564564-Responsible-Builder-Policy)

`ZERO_PROMOTION_TARGETS`에 허용된 별칭과 대상을 JSON으로 넣는다. 운영자가 관리하는 공간은 `own_space`, 운영 규칙이 홍보를 허용하는 공간은 `promotion_allowed`를 쓴다.

```dotenv
ZERO_PROMOTION_TARGETS='{"team":{"platform":"slack","destination_id":"허용된-채널-ID","permission":"own_space"}}'
```

플랫폼 비용을 확인하고 기존 계정의 필요 최소 권한만 설정한다. 읽기 수집용 토큰을 이미 연결했다면, 게시용 API 권한은 별도로 확인한다. [Telegram Bot API](https://core.telegram.org/bots/api#sendmessage) · [Discord 메시지 만들기](https://discord.com/developers/docs/resources/message#create-message) · [Slack chat.postMessage](https://docs.slack.dev/reference/methods/chat.postMessage/) · [X 포스트 생성](https://docs.x.com/x-api/posts/create-post) · [Reddit API](https://www.reddit.com/dev/api/#POST_api_submit)

X·Reddit의 경우 게시가 허용되고 추가 호출 비용이 없는 설정을 확인한 뒤 대상에 `"zero_extra_cost": true`를 넣는다.

## 게시

1. MCP의 `prepare_promotion_post`에 대상 별칭, 실제 보상 공고 URL, 홍보 문안을 전달한다. 글의 첫 줄에 `[광고]` 또는 `[Ad]`를 표시하고 업체 조건에 맞는 이해관계 공개 문구를 포함한다. Reddit 글은 제목도 입력한다.
2. 같은 데이터 폴더를 사용하는 터미널에서 `uv run --frozen python -m zero_agent.promotion publish '<게시 ID>'`를 실행한다. 문안과 대상을 확인하고 `게시 승인`을 입력한다.
3. 제공처가 메시지 또는 게시물 ID를 확인하면 게시 완료로 저장한다. 응답이 불명확한 상태에서는 먼저 플랫폼의 게시 내역을 확인한다. 같은 게시 ID의 자동 재전송은 차단한다.

실제 보상은 공고 운영자가 확인한 지급과 수령 계좌·지갑 내역을 대조한다.
