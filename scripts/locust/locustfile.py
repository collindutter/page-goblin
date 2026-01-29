"""Locust load testing configuration for Page Goblin.

Run with:
    locust --host=https://pagegoblin.club

Then open http://localhost:8089 to configure and start the test.

Credentials: Create test_users.csv with username,password rows.
See test_users.csv.example for the format.

Credentials are reused cyclically, so you can spawn more users than accounts.
For example, with 1 account you can spawn 100 concurrent users (all using that account).
"""

# ruff: noqa: S311

import csv
import random
import re
from pathlib import Path

from locust import HttpUser, constant, task

# Load test credentials from CSV file
_user_credentials_list = None


def _load_credentials_from_csv(csv_path: str = "test_users.csv") -> list[tuple[str, str]]:
    """Load user credentials from CSV file into a list.

    Credentials can be reused, so you can spawn more Locust users than accounts.

    Args:
        csv_path: Path to CSV file with 'username' and 'password' columns.

    Returns:
        List of (username, password) tuples.

    Raises:
        FileNotFoundError: If CSV file doesn't exist.
        ValueError: If CSV is empty or malformed.
    """
    credentials = []
    csv_file = Path(csv_path)

    if not csv_file.exists():
        msg = (
            f"Credentials file '{csv_path}' not found. "
            f"Create it with username,password rows. See test_users.csv.example for format."
        )
        raise FileNotFoundError(msg)

    with csv_file.open() as f:
        reader = csv.DictReader(f)
        credentials.extend(
            (row["username"], row["password"]) for row in reader if "username" in row and "password" in row
        )

    if not credentials:
        msg = f"No credentials found in '{csv_path}'. Ensure it has 'username' and 'password' columns."
        raise ValueError(msg)

    return credentials


def _get_credentials() -> tuple[str, str]:
    """Get credentials for a user, with reuse support.

    Randomly selects credentials from the CSV file, allowing the same
    credentials to be used by multiple concurrent Locust users.

    Returns:
        Tuple of (username, password).
    """
    global _user_credentials_list  # noqa: PLW0603

    # Load CSV credentials on first call (lazy loading)
    if _user_credentials_list is None:
        _user_credentials_list = _load_credentials_from_csv()

    # Randomly pick credentials (allows reuse)
    return random.choice(_user_credentials_list)


class AnonymousUser(HttpUser):
    """Simulates anonymous users browsing the site."""

    # Wait time options (uncomment the one you want):
    wait_time = constant(0)  # MAXIMUM LOAD: No wait, continuous requests
    # wait_time = between(0.1, 0.3)  # VERY AGGRESSIVE: 200-600 req/min per user  # noqa: ERA001
    # wait_time = between(0.5, 2)  # AGGRESSIVE: 30-120 req/min per user  # noqa: ERA001
    # wait_time = between(1, 5)  # MODERATE: 12-60 req/min per user  # noqa: ERA001

    @task(10)
    def view_homepage(self) -> None:
        """Visit the homepage."""
        self.client.get("/", name="Homepage")

    @task(5)
    def view_activities(self) -> None:
        """View the global activity feed."""
        self.client.get("/activities/", name="Global Activities")

    @task(3)
    def view_feedback_page(self) -> None:
        """View the feedback page."""
        self.client.get("/feedback/", name="Feedback Page")


class AuthenticatedUser(HttpUser):
    """Simulates authenticated users performing common actions.

    Uses credentials from test_users.csv. Each spawned user gets
    unique credentials from the CSV file.
    """

    # Wait time options (uncomment the one you want):
    wait_time = constant(0)  # MAXIMUM LOAD: No wait, continuous requests
    # wait_time = between(0.1, 0.3)  # VERY AGGRESSIVE: 200-600 req/min per user  # noqa: ERA001
    # wait_time = between(0.5, 3)  # AGGRESSIVE: 20-120 req/min per user  # noqa: ERA001
    # wait_time = between(2, 8)  # MODERATE: 8-30 req/min per user  # noqa: ERA001

    def on_start(self) -> None:
        """Log in using configured credentials.

        Gets credentials from either CSV file or environment variables.
        """
        # Get credentials for this user
        username, password = _get_credentials()

        # Get the login page to extract CSRF token
        response = self.client.get("/accounts/login/", name="GET /accounts/login/")

        # Extract CSRF token from the response
        csrf_token = None
        csrf_match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', response.text)
        if csrf_match:
            csrf_token = csrf_match.group(1)

        if not csrf_token:
            self.environment.runner.quit()
            return

        # Log in with credentials
        login_response = self.client.post(
            "/accounts/login/",
            data={
                "login": username,
                "password": password,
                "csrfmiddlewaretoken": csrf_token,
            },
            headers={
                "Referer": f"{self.client.base_url}/accounts/login/",
            },
            name="POST /accounts/login/",
        )

        # Check if login was successful (should redirect to home)
        if login_response.status_code not in (200, 302):
            msg = f"Login failed with status {login_response.status_code}"
            raise Exception(msg)  # noqa: TRY002

    @task(10)
    def view_dashboard(self) -> None:
        """View the user's dashboard (homepage when authenticated)."""
        self.client.get("/", name="Dashboard")

    @task(5)
    def view_my_ratings(self) -> None:
        """View personal ratings page."""
        self.client.get("/my-ratings/", name="My Ratings")

    @task(5)
    def view_profile(self) -> None:
        """View account profile."""
        self.client.get("/accounts/profile/", name="Profile")

    @task(3)
    def view_notification_settings(self) -> None:
        """View notification settings."""
        self.client.get("/accounts/notifications/", name="Notification Settings")

    @task(3)
    def view_global_ranking(self) -> None:
        """View global ranking page."""
        self.client.get("/global-ranking/", name="Global Ranking")

    @task(2)
    def view_global_activities(self) -> None:
        """View global activity feed."""
        self.client.get("/activities/", name="Global Activities")


class BookClubMember(HttpUser):
    """Simulates users actively participating in book clubs.

    Uses credentials from test_users.csv and automatically discovers
    the user's book clubs from their dashboard.
    """

    # Wait time options (uncomment the one you want):
    wait_time = constant(0)  # MAXIMUM LOAD: No wait, continuous requests
    # wait_time = between(0.1, 0.5)  # VERY AGGRESSIVE: 120-600 req/min per user  # noqa: ERA001
    # wait_time = between(1, 5)  # AGGRESSIVE: 12-60 req/min per user  # noqa: ERA001
    # wait_time = between(3, 10)  # MODERATE: 6-20 req/min per user  # noqa: ERA001

    def on_start(self) -> None:
        """Log in and discover book clubs.

        Gets credentials from either CSV file or environment variables,
        then extracts book club IDs from the dashboard.
        """
        # Get credentials for this user
        username, password = _get_credentials()

        # Get the login page to extract CSRF token
        response = self.client.get("/accounts/login/", name="GET /accounts/login/")

        # Extract CSRF token from the response
        csrf_token = None
        csrf_match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', response.text)
        if csrf_match:
            csrf_token = csrf_match.group(1)

        if not csrf_token:
            self.environment.runner.quit()
            return

        # Log in with credentials
        login_response = self.client.post(
            "/accounts/login/",
            data={
                "login": username,
                "password": password,
                "csrfmiddlewaretoken": csrf_token,
            },
            headers={
                "Referer": f"{self.client.base_url}/accounts/login/",
            },
            name="POST /accounts/login/",
        )

        # Check if login was successful
        if login_response.status_code not in (200, 302):
            msg = f"Login failed with status {login_response.status_code}"
            raise Exception(msg)  # noqa: TRY002

        # Get dashboard to extract book club IDs
        dashboard_response = self.client.get("/", name="Dashboard (discovering book clubs)")

        # Extract book club IDs from URLs in the dashboard
        # Look for patterns like /book-clubs/<uuid>/
        uuid_pattern = r"/book-clubs/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/"
        self.book_club_ids = list(set(re.findall(uuid_pattern, dashboard_response.text)))

        if not self.book_club_ids:
            # No book clubs found, but don't quit - just log it
            pass

    @task(10)
    def view_book_club_detail(self) -> None:
        """View a book club's main page."""
        if not hasattr(self, "book_club_ids") or not self.book_club_ids:
            return
        club_id = random.choice(self.book_club_ids)
        self.client.get(f"/book-clubs/{club_id}/", name="Book Club Detail")

    @task(8)
    def view_book_club_books(self) -> None:
        """View the book list for a book club."""
        if not hasattr(self, "book_club_ids") or not self.book_club_ids:
            return
        club_id = random.choice(self.book_club_ids)
        self.client.get(f"/book-clubs/{club_id}/books/", name="Book Club Books")

    @task(6)
    def view_polls(self) -> None:
        """View polls for a book club."""
        if not hasattr(self, "book_club_ids") or not self.book_club_ids:
            return
        club_id = random.choice(self.book_club_ids)
        self.client.get(f"/book-clubs/{club_id}/polls/", name="Poll List")

    @task(5)
    def view_members(self) -> None:
        """View book club members."""
        if not hasattr(self, "book_club_ids") or not self.book_club_ids:
            return
        club_id = random.choice(self.book_club_ids)
        self.client.get(f"/book-clubs/{club_id}/members/", name="Book Club Members")

    @task(4)
    def view_meetings(self) -> None:
        """View meetings for a book club."""
        if not hasattr(self, "book_club_ids") or not self.book_club_ids:
            return
        club_id = random.choice(self.book_club_ids)
        self.client.get(f"/book-clubs/{club_id}/meetings/", name="Meeting List")

    @task(3)
    def view_stats(self) -> None:
        """View book club statistics."""
        if not hasattr(self, "book_club_ids") or not self.book_club_ids:
            return
        club_id = random.choice(self.book_club_ids)
        self.client.get(f"/book-clubs/{club_id}/stats/", name="Book Club Stats")

    @task(3)
    def view_activities(self) -> None:
        """View book club activity feed."""
        if not hasattr(self, "book_club_ids") or not self.book_club_ids:
            return
        club_id = random.choice(self.book_club_ids)
        self.client.get(f"/book-clubs/{club_id}/activities/", name="Book Club Activities")

    @task(2)
    def view_user_ranking(self) -> None:
        """View personal book ranking for a club."""
        if not hasattr(self, "book_club_ids") or not self.book_club_ids:
            return
        club_id = random.choice(self.book_club_ids)
        self.client.get(f"/book-clubs/{club_id}/my-ranking/", name="User Ranking")
