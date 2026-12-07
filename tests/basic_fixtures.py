# type: ignore
import pytest
from .basic_factories import *
from datetime import datetime, timedelta

from db_models.sub_election_model import SubElection_DB
from db_models.election_post_model import ElectionPost_DB
from db_models.post_model import Post_DB
from db_models.council_model import Council_DB
from db_models.permission_model import Permission_DB
from db_models.election_model import Election_DB


@pytest.fixture
def user1_data():
    return user_data_factory(email="test1@example.com", last_name="User1", program="F", telephone_number="+46701234567")


@pytest.fixture
def user2_data():
    return user_data_factory(
        email="test2@example.com", last_name="User2", program="Pi", telephone_number="+46707654321"
    )


@pytest.fixture
def registered_user(client, user1_data):
    """Registers and returns user1_data."""
    client.post("/auth/register", json=user1_data)
    return user1_data


@pytest.fixture
def registered_users(client, user1_data, user2_data):
    """Registers multiple users and returns their data."""
    client.post("/auth/register", json=user1_data)
    client.post("/auth/register", json=user2_data)
    return [user1_data, user2_data]


@pytest.fixture
def admin_council(db_session):
    """Create and return a council for the admin user."""
    council = Council_DB(
        name_sv="AdminCouncilSV",
        description_sv="Svensk beskrivning för admins",
        name_en="AdminCouncilEN",
        description_en="English description for admins",
    )
    db_session.add(council)
    db_session.commit()
    return council


@pytest.fixture
def admin_post(db_session, admin_council):
    """Create and return an admin post."""
    post = Post_DB(
        name_sv="AdminPostSV",
        name_en="AdminPost",
        description_en="AdminDescriptionEn",
        description_sv="AdminDescriptionSv",
        council_id=admin_council.id,
        elected_user_recommended_limit=1,
        elected_user_max_limit=2,
        elected_at_semester="HT",
        elected_by="Guild",
    )
    db_session.add(post)
    db_session.commit()

    # Assign all permissions which we have in seed.py to the admin post
    permissions = [
        Permission_DB(action="manage", target="Permission"),
        Permission_DB(action="view", target="User"),
        Permission_DB(action="manage", target="Event"),
        Permission_DB(action="manage", target="Post"),
        Permission_DB(action="manage", target="Teknologappen"),
        Permission_DB(action="manage", target="News"),
        Permission_DB(action="manage", target="Song"),
        Permission_DB(action="manage", target="Gallery"),
        Permission_DB(action="manage", target="Ads"),
        Permission_DB(action="manage", target="Car"),
        Permission_DB(action="view", target="Election"),
        Permission_DB(action="manage", target="Election"),
        Permission_DB(action="manage", target="Cafe"),
        Permission_DB(action="manage", target="Groups"),
        Permission_DB(action="view", target="Groups"),
        Permission_DB(action="manage", target="UserDoorAccess"),
        Permission_DB(action="view", target="UserDoorAccess"),
        Permission_DB(action="manage", target="AdventureMissions"),
        Permission_DB(action="manage", target="Nollning"),
        Permission_DB(action="view", target="Nollning"),
        Permission_DB(action="manage", target="Tags"),
        Permission_DB(action="manage", target="Council"),
        Permission_DB(action="view", target="Council"),
        Permission_DB(action="manage", target="User"),
        Permission_DB(action="manage", target="RoomBookings"),
        Permission_DB(action="manage", target="EncloseMoose"),
        Permission_DB(action="view", target="UserPost"),
        Permission_DB(action="manage", target="UserPost"),
        Permission_DB(action="view", target="RoomBookings"),
        Permission_DB(action="manage", target="RoomBookings"),
        Permission_DB(action="view", target="Document"),
        Permission_DB(action="manage", target="Document"),
        Permission_DB(action="view", target="GuildMeeting"),
        Permission_DB(action="manage", target="GuildMeeting"),
        Permission_DB(action="view", target="Tools"),
        Permission_DB(action="manage", target="Tools"),
        Permission_DB(action="view", target="ToolBookings"),
        Permission_DB(action="manage", target="ToolBookings"),
        Permission_DB(action="view", target="Keyvals"),
        Permission_DB(action="manage", target="Keyvals"),
    ]
    post.permissions.extend(permissions)
    db_session.commit()

    return post


@pytest.fixture
def super_user_post(db_session, admin_council):
    """Create and return a post which has only the "super" - "User" permission."""

    post = Post_DB(
        name_sv="SuperUserPostSV",
        name_en="SuperUserPostEN",
        description_en="SuperUserDescriptionEn",
        description_sv="SuperUserDescriptionSv",
        council_id=admin_council.id,
        elected_user_recommended_limit=1,
        elected_user_max_limit=2,
        elected_at_semester="HT",
        elected_by="Guild",
    )
    db_session.add(post)
    db_session.commit()

    permissions = [
        Permission_DB(action="super", target="User"),
    ]
    post.permissions.extend(permissions)
    db_session.commit()

    return post


@pytest.fixture
def manage_user_post(db_session, admin_council):
    """Create and return a post which has only the "manage" - "User" permission."""

    post = Post_DB(
        name_sv="ManageUserPostSV",
        name_en="ManageUserPostEN",
        description_en="ManageUserDescriptionEn",
        description_sv="ManageUserDescriptionSv",
        council_id=admin_council.id,
        elected_user_recommended_limit=1,
        elected_user_max_limit=2,
        elected_at_semester="HT",
        elected_by="Guild",
    )
    db_session.add(post)
    db_session.commit()

    permissions = [
        Permission_DB(action="manage", target="User"),
    ]
    post.permissions.extend(permissions)
    db_session.commit()

    return post


@pytest.fixture
def view_user_post(db_session, admin_council):
    """Create and return a post which has only the "view" - "User" permission."""

    post = Post_DB(
        name_sv="ViewUserPostSV",
        name_en="ViewUserPostEN",
        description_en="ViewUserDescriptionEn",
        description_sv="ViewUserDescriptionSv",
        council_id=admin_council.id,
        elected_user_recommended_limit=1,
        elected_user_max_limit=2,
        elected_at_semester="HT",
        elected_by="Guild",
    )
    db_session.add(post)
    db_session.commit()

    permissions = [
        Permission_DB(action="view", target="User"),
    ]
    post.permissions.extend(permissions)
    db_session.commit()

    return post


@pytest.fixture
def admin_user(client, db_session, admin_post):
    """Create and return a full admin user with the admin post and permissions."""

    user_data = user_data_factory(
        email="admin@example.com", first_name="Admin", last_name="User", password="Password123"
    )
    user_in_db = create_membered_user(client, db_session, **user_data)

    # Assign admin post
    user_in_db.posts.append(admin_post)
    db_session.commit()

    return user_in_db


@pytest.fixture
def membered_user(client, db_session):
    """Create and return a user who is a member and verified."""
    user_data = user_data_factory(
        email="member@example.com", first_name="Member", last_name="User", password="Password123"
    )
    user = create_membered_user(client, db_session, **user_data)

    return user


@pytest.fixture()
def admin_token(client, admin_user):
    """Create an admin user and return its access token."""

    resp = client.post("/auth/login", data={"username": "admin@example.com", "password": "Password123"})
    return resp.json()["access_token"]


@pytest.fixture()
def member_token(client, membered_user):
    """Create a member user and return its access token."""

    resp = client.post("/auth/login", data={"username": "member@example.com", "password": "Password123"})
    return resp.json()["access_token"]


@pytest.fixture()
def member_council_id(client, db_session, membered_user):
    """Create a useless council with a member user and return its ID."""

    council = Council_DB(
        name_sv="MemberCouncilSV",
        description_sv="Svensk beskrivning för medlemmar",
        name_en="MemberCouncilEN",
        description_en="English description for members",
    )
    db_session.add(council)
    db_session.commit()

    post = Post_DB(
        name_en="rkngkr",
        name_sv="kejfk",
        description_en="jrv",
        description_sv="rekngvrjn",
        council_id=council.id,
        elected_user_recommended_limit=1,
        elected_user_max_limit=2,
        elected_at_semester="HT and VT",
        elected_by="Board",
    )
    db_session.add(post)
    db_session.commit()

    membered_user.posts.append(post)
    db_session.commit()

    return council.id


@pytest.fixture()
def member_post(db_session, member_council_id):
    """Return the post DB object just created for the member council."""

    post = db_session.query(Post_DB).filter_by(council_id=member_council_id).first()
    assert post is not None, "No post found for the member council"
    return post


@pytest.fixture()
def admin_council_id(db_session, admin_user):
    """Create a council with an admin user and return its ID."""

    # Extract the admin council ID from the admin user, everything created via admin_user fixture
    council_id = admin_user.posts[0].council_id

    return council_id


@pytest.fixture()
def non_membered_user(client, db_session):
    """Create and return a user who is not a member."""
    user_data = user_data_factory(
        email="non-member@example.com", first_name="NonMember", last_name="User", password="Password123"
    )
    user = create_membered_user(client, db_session, **user_data)
    # Ensure the user is not a member
    user.is_member = False
    user.is_verified = True  # Still verified
    db_session.commit()
    return user


@pytest.fixture()
def non_member_token(client, non_membered_user):
    """Create a non-member user and return its access token."""
    resp = client.post("/auth/login", data={"username": "non-member@example.com", "password": "Password123"})
    return resp.json()["access_token"]


@pytest.fixture()
def example_file():
    """Creates a test pdf file and returns it as a file-like object"""
    from reportlab.pdfgen import canvas

    pdf_file = "simple_test_document.pdf"

    # Create a simple PDF
    c = canvas.Canvas(pdf_file)
    c.drawString(100, 750, "Hello, World!")
    c.save()
    # Return as (filename, file_object, content_type)
    f = open(pdf_file, "rb")
    return (pdf_file, f, "application/pdf")


@pytest.fixture()
def open_election(db_session):
    """Create and return an election that is currently open."""

    now = datetime.now(timezone.utc)
    start_time = (now - timedelta(days=1)).isoformat()

    election = Election_DB(
        title_sv="Öppen val",
        title_en="Open Election",
        description_sv="Ett val som är öppet",
        description_en="An election that is open",
        start_time=start_time,
        visible=True,
    )
    db_session.add(election)
    db_session.commit()
    db_session.refresh(election)
    return election


@pytest.fixture()
def open_sub_election(db_session, open_election, admin_post, member_post):
    """Create and return a sub-election that is currently open with two posts."""

    now = datetime.now(timezone.utc)
    end_time = (now + timedelta(days=1)).isoformat()

    admin_election_post = ElectionPost_DB(post_id=admin_post.id)
    member_election_post = ElectionPost_DB(post_id=member_post.id)

    sub_election = SubElection_DB(
        election_id=open_election.election_id,
        title_sv="Öppen delval",
        title_en="Open Sub Election",
        end_time=end_time,
        election_posts=[admin_election_post, member_election_post],
    )
    db_session.add(sub_election)
    db_session.commit()
    db_session.refresh(sub_election)
    return sub_election


@pytest.fixture()
def event(client, admin_token, admin_council_id):
    """Create and return a plain event which is open for signup."""

    response = client.post(
        "/events/", json=event_data_factory(council_id=admin_council_id), headers=auth_headers(admin_token)
    )
    assert response.status_code in (200, 201), response.text

    return response.json()


@pytest.fixture()
def song_category(client, admin_token):
    """Create and return a song category."""

    response = client.post("/songs-category/", json=category_data(), headers=auth_headers(admin_token))
    assert response.status_code in (200, 201), response.text
    return response.json()


@pytest.fixture()
def song(client, admin_token, song_category):
    """Create and return a song in the shared song category."""

    response = client.post("/songs/", json=song_data(song_category["id"]), headers=auth_headers(admin_token))
    assert response.status_code in (200, 201), response.text
    return response.json()


@pytest.fixture()
def nollning_event(client, admin_token, admin_council_id):
    """Create and return a nollning event which only accepts groups of type "Mentor"."""

    response = client.post(
        "/events/",
        json=event_data_factory(
            council_id=admin_council_id,
            is_nollning_event=True,
            mentor_group_types=["Mentor"],
            priorities=["Nolla", "Gruppfadder", "Uppdragsfadder"],
        ),
        headers=auth_headers(admin_token),
    )
    assert response.status_code in (200, 201), response.text

    return response.json()


@pytest.fixture()
def mentor_group(db_session, membered_user):
    """Create a group of type "Mentor" in this year's nollning, with the member user as a mentee."""

    group = add_user_to_group(db_session, membered_user, "Fadderiet", "Mentor", "Mentee")
    return add_group_to_current_nollning(db_session, group)


@pytest.fixture()
def mission_group(db_session, membered_user):
    """Create a group of type "Mission" in this year's nollning, with the member user as a mentee."""

    group = add_user_to_group(db_session, membered_user, "Uppdraget", "Mission", "Mentee")
    return add_group_to_current_nollning(db_session, group)


@pytest.fixture()
def last_years_mentor_group(db_session, membered_user):
    """Create a group of type "Mentor" in last year's nollning, with the member user as a mentee."""

    group = add_user_to_group(db_session, membered_user, "Förfadderiet", "Mentor", "Mentee")
    return add_group_to_nollning(db_session, group, datetime.now(timezone.utc).year - 1)
