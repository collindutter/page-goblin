# Load Testing with Locust

This document explains how to perform load testing on Page Goblin using [Locust](https://locust.io/).

## Quick Start

### 1. Install Dependencies

```bash
mise run install
```

This will install Locust along with other development dependencies.

### 2. Run Load Tests

#### Against Production (https://pagegoblin.club)

```bash
mise run loadtest
```

#### Against a Different Host

```bash
mise run loadtest http://localhost:8000
```

Or use Locust directly:

```bash
uv run locust --host https://your-domain.com
```

### 3. Configure and Start Tests

After running the command above:

1. Open http://localhost:8089 in your browser
2. Configure the test parameters:
   - **Number of users**: Total users to simulate (start with 10-50)
   - **Spawn rate**: Users to add per second (start with 1-5)
   - **User class**: Select which user types to simulate (AnonymousUser, AuthenticatedUser, BookClubMember, or all)
3. Click "Start swarming" to begin the test
4. Monitor the real-time statistics and charts

**Note:** AuthenticatedUser and BookClubMember will automatically log in using demo credentials - no additional setup required!

## User Classes

The `locustfile.py` defines three user types with different behaviors:

### 1. AnonymousUser

Simulates visitors browsing public pages.

**Endpoints tested:**
- Homepage (/)
- Global activities (/activities/)
- Feedback page (/feedback/)

**Usage:** Enabled by default. Good for testing public-facing pages without authentication.

### 2. AuthenticatedUser

Simulates logged-in users accessing their personal pages.

**Endpoints tested:**
- Dashboard (/)
- My ratings (/my-ratings/)
- Profile (/accounts/profile/)
- Notification settings (/accounts/notifications/)
- Global ranking (/global-ranking/)

**Authentication:** Automatically logs in using demo credentials. Each simulated user gets their own isolated ephemeral demo session with pre-seeded data.

### 3. BookClubMember

Simulates active book club members browsing club-specific content.

**Endpoints tested:**
- Book club details
- Book lists
- Polls
- Members
- Meetings
- Statistics
- Activity feeds
- Personal rankings

**Authentication:** Automatically logs in using demo credentials and discovers book clubs from the dashboard. Each demo session includes pre-seeded book clubs with realistic history.

## Authentication Configuration

Load tests require a CSV file with test user credentials.

### Setup

1. **Create `scripts/locust/test_users.csv`**:

```csv
username,password
user1@example.com,password1
user2@example.com,password2
user3@example.com,password3
user4@example.com,password4
```

**Tip:** Copy `scripts/locust/test_users.csv.example` and fill in your test accounts.

2. **Create test accounts** on your target server:
   - Create regular user accounts (not demo accounts)
   - Give them realistic usernames/passwords
   - Pre-seed with book clubs, polls, and meetings for realistic testing

**Benefits of this approach:**
- Credentials are reused cyclically (1 account = unlimited concurrent users)
- Avoids rate limiting issues with real accounts
- Supports high concurrency even with few accounts
- Matches Locust best practices

**How it works:**
- Credentials are loaded once at startup into a list
- Each spawned user randomly picks credentials from the list
- Same credentials can be used by multiple concurrent users
- Each authenticated session is independent (different session cookies)

### Important Notes

- **Don't use demo credentials** for load testing - they're rate-limited to 1 session per IP per minute
- **Credentials are reused:** You can spawn 100 concurrent users with just 1 account in the CSV
- **Each user gets a separate session:** Multiple Locust users can share the same account credentials simultaneously
- Test accounts should have realistic data (book clubs, polls, meetings) for meaningful results

### Scaling Examples

With your current `scripts/locust/test_users.csv` (1 account):
- ✅ Spawn 1 user of each type = 3 concurrent sessions
- ✅ Spawn 50 AnonymousUser + 25 AuthenticatedUser + 25 BookClubMember = 100 concurrent sessions
- ✅ All sessions use your account but maintain separate login sessions

## Selecting User Types

By default, Locust runs all user classes. To run specific user types:

```bash
# Run only anonymous users (RECOMMENDED for load testing)
uv run locust --host https://pagegoblin.club AnonymousUser

# Run multiple specific types
uv run locust --host https://pagegoblin.club AnonymousUser AuthenticatedUser
```

**Tip:** Start with `AnonymousUser` only for quick public endpoint testing, then add authenticated user classes once you've set up test accounts in `scripts/locust/test_users.csv`.

## Adjusting Load Intensity

The locustfile is configured for **MAXIMUM load testing** with NO wait time between requests:

- **All user classes**: `wait_time = constant(0)` - Continuous requests, no delay

Each user will hammer your server as fast as it can respond!

**To adjust load intensity**, uncomment different `wait_time` options in `locustfile.py`:

```python
# MAXIMUM LOAD (current setting):
wait_time = constant(0)  # No wait, continuous requests
# Expected: 200-1000+ req/min per user (depends on response times)

# VERY AGGRESSIVE:
wait_time = between(0.1, 0.3)  # 200-600 req/min per user

# AGGRESSIVE:
wait_time = between(0.5, 2)  # 30-120 req/min per user

# MODERATE (realistic user behavior):
wait_time = between(2, 8)  # 8-30 req/min per user
```

### Achieving High RPS

With `constant(0)` (current setting):

| Users | Expected RPS | Notes |
|-------|-------------|-------|
| 10 | 50-200 RPS | Good starting point |
| 50 | 250-1000 RPS | Moderate load |
| 100 | 500-2000 RPS | Heavy load |
| 200 | 1000-4000+ RPS | Very heavy load |

**Actual RPS depends on:**
- Server response times (faster responses = more RPS)
- Network latency
- Number of tasks per user class
- Mix of AnonymousUser vs authenticated users (login overhead)

## Advanced Configuration

### Command Line Options

```bash
# Run headless (no web UI) with 100 users at 10 spawn rate for 5 minutes
uv run locust --host https://pagegoblin.club \
  --headless \
  --users 100 \
  --spawn-rate 10 \
  --run-time 5m

# Export results to CSV
uv run locust --host https://pagegoblin.club \
  --headless \
  --users 50 \
  --spawn-rate 5 \
  --run-time 2m \
  --csv=results \
  --html=report.html
```

### Task Weights

Tasks in the locustfile have weights (the number in `@task(N)`):
- Higher numbers = more frequent execution
- Example: `@task(10)` runs 2x more often than `@task(5)`

Adjust these weights to simulate realistic user behavior patterns.

## Interpreting Results

### Key Metrics

- **Requests/s**: Throughput - requests handled per second
- **Response Times**: P50, P95, P99 percentiles
- **Failure Rate**: Percentage of failed requests
- **Users**: Current number of simulated users

### What to Look For

- **Performance degradation**: Response times increasing as users increase
- **Error spikes**: Failed requests or HTTP errors
- **Bottlenecks**: Specific endpoints with slow response times
- **Capacity limits**: Point where system stops scaling linearly

## Best Practices

1. **Start small**: Begin with 10-50 users and gradually increase
2. **Test incrementally**: Don't jump straight to max load
3. **Monitor the server**: Use Django's logging, database monitoring, and application monitoring tools
4. **Test realistic scenarios**: Weight tasks based on actual user behavior
5. **Use production-like data**: Ensure test environment has realistic data volumes
6. **Test during off-peak hours**: Avoid impacting real users
7. **Set reasonable limits**: Don't overwhelm your infrastructure unnecessarily

## Troubleshooting

### "Connection refused" errors
- Ensure the target host is accessible
- Check firewall rules and network connectivity

### Authentication failures
- Verify credentials in `on_start()` method
- Check that CSRF tokens are handled properly
- Ensure session cookies are being maintained

### High failure rates
- Check server logs for errors
- Reduce load to identify breaking point
- Verify endpoints are correct and accessible

## Resources

- [Locust Documentation](https://docs.locust.io/)
- [Locust Best Practices](https://docs.locust.io/en/stable/writing-a-locustfile.html#writing-a-locustfile)
- [Django Performance Testing](https://docs.djangoproject.com/en/stable/topics/performance/)
