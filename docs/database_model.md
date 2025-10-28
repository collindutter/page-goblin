```mermaid
erDiagram
    USERS {
        string id PK
        string username
        string phone
        string display_name
        int created_s
        int last_updated_s
    }

    BOOK_CLUBS {
        string id PK
        string name
        int created_s
        int last_updated_s
    }

    USER_BOOK_CLUBS {
        string user_id FK
        string book_club_id FK
        bool is_admin
        int created_s
        int last_updated_s
    }

    BOOK_CLUB_CONFIGURATION {
        string book_club_id FK
        int meeting_frequency_days
        int created_s
        int last_updated_s
    }

    BOOKS {
        string id PK
        string title
        string author
    }

    BOOK_CLUB_POLLS {
        string id PK
        string book_club_id FK
        string owned_by_user_id FK
        string voting_type
        int poll_closes_at_s
        int created_s
        int last_updated_s
    }

    BOOK_CLUB_POLL_OPTIONS {
        string id PK
        string poll_id FK
        string book_id FK
        int option_index
        int created_s
    }

    BOOK_CLUB_POLL_VOTES {
        string id PK
        string poll_id FK
        string user_id FK
        int created_s
    }

    BOOK_CLUB_POLL_VOTE_OPTIONS {
        string vote_id FK
        string option_id FK
        int rank
    }

    MEETINGS {
        string id PK
        string book_club_id FK
        string in_charge_user_id FK
        string book_id FK
        int meeting_at_s
        string meeting_location
    }

    BOOK_CLUB_RATINGS {
        string meeting_id FK
        string rated_by_user_id FK
        float rating
        int created_s
    }

    %% === Relationships ===
    USERS ||--o{ USER_BOOK_CLUBS : "belongs to many"
    BOOK_CLUBS ||--o{ USER_BOOK_CLUBS : "has many members"
    BOOK_CLUBS ||--|| BOOK_CLUB_CONFIGURATION : "has configuration"
    BOOK_CLUBS ||--o{ BOOK_CLUB_POLLS : "has polls"
    USERS ||--o{ BOOK_CLUB_POLLS : "owns polls"
    BOOK_CLUB_POLLS ||--o{ BOOK_CLUB_POLL_OPTIONS : "has options"
    BOOKS ||--o{ BOOK_CLUB_POLL_OPTIONS : "are poll options"
    BOOK_CLUB_POLLS ||--o{ BOOK_CLUB_POLL_VOTES : "has votes"
    USERS ||--o{ BOOK_CLUB_POLL_VOTES : "casts votes"
    BOOK_CLUB_POLL_VOTES ||--o{ BOOK_CLUB_POLL_VOTE_OPTIONS : "includes vote choices"
    BOOK_CLUB_POLL_OPTIONS ||--o{ BOOK_CLUB_POLL_VOTE_OPTIONS : "are voted on"
    BOOK_CLUBS ||--o{ MEETINGS : "has meetings"
    USERS ||--o{ MEETINGS : "leads meetings"
    BOOKS ||--o{ MEETINGS : "are discussed"
    MEETINGS ||--o{ BOOK_CLUB_RATINGS : "are rated"
    USERS ||--o{ BOOK_CLUB_RATINGS : "gives ratings"

    %% Notes:
    %% - voting_type: "ranked_choice" or "standard"
```
