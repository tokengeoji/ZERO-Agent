# 보상형 홍보 작성과 게시

ZERO는 웹에서 보상 공고를 찾아 원문 URL과 조건을 검토한다. 홍보 조건을 확인하면 해당 기능을 실제로 검증하고 원본 문안을 준비한다. 게시 상태는 모집처의 심사, 지급 승인, 입금과 별도로 확인한다. 허용된 채널·본인 계정과 실제 역할에 맞춰 한 건씩 게시한다.

## 채널 한 곳 연결

토큰은 로컬의 비공개 `.env` 또는 운영 환경의 비밀 설정에 입력한다. 서버가 같은 `DATA_DIR`를 사용하도록 지정한다. `get_promotion_connections`는 설정 여부와 게시 대상 별칭만 돌려준다.

| 플랫폼 | 인증 설정 | 대상 설정 |
|---|---|---|
| Telegram | `ZERO_PROMOTION_TELEGRAM_BOT_TOKEN` | 봇이 게시 권한을 받은 그룹·채널의 숫자 ID |
| Discord | `ZERO_PROMOTION_DISCORD_BOT_TOKEN` | 봇이 `Send Messages` 권한을 받은 채널 ID |
| Slack | `ZERO_PROMOTION_SLACK_BOT_TOKEN` | `chat:write` 앱이 초대된 채널 ID |
| X | `ZERO_PROMOTION_X_USER_TOKEN` | 공식 API 사용자 권한으로 인증한 본인 숫자 사용자 ID. 앱의 호출 조건·요금 확인 |
| Reddit | `ZERO_PROMOTION_REDDIT_USER_TOKEN` | 홍보가 허용된 서브레딧 이름, `expected_username`과 플랫폼 형식의 `user_agent` |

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
