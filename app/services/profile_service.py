"""
CampusConnect — app/services/profile_service.py

Profile creation, editing, photo upload, and view-sanitisation.

Key responsibilities
────────────────────
• create_student_profile / upsert_student_profile
• create_faculty_profile / upsert_faculty_profile
• build_profile_view      — sanitise for viewing by another user
• build_card_view         — sanitise for discovery result cards
• validate_and_process_image — Pillow-based validation + re-encode
• save_profile_photo / delete_profile_photo
• get_viewer_unit_id      — derive viewer's unit from role_appointments
• assert_viewer_in_unit   — 403 if viewer has no appointment in unit

Privacy rules (enforced here, not in templates)
────────────────────────────────────────────────
PRIVATE fields are set to None in build_profile_view / build_card_view.
Templates receive a sanitised object — never raw profile model instances
for cross-user views.

Photo replacement ordering (per approved plan §6)
──────────────────────────────────────────────────
1. validate_and_process_image → bytes
2. save_profile_photo         → new_filename  (write new file to disk)
3. old_filename = profile.photo_filename
4. profile.photo_filename = new_filename
5. db.session.commit()                        (commit DB — new file is live)
6. attempt to delete old file (log failure, do not raise)
"""

from __future__ import annotations

import io
import logging
import os
import re
import types
import uuid
from typing import Optional

from flask import abort, current_app

from ..extensions import db
from ..models.profile import StudentProfile, FacultyProfile, ProfileVisibility
from ..models.rbac import RoleAppointment, AppointmentStatus
from ..models.user import AccountStatus
from ..services.rbac_service import get_active_appointment_any_role

logger = logging.getLogger(__name__)

# ── Image validation constants ────────────────────────────────────────────────

ALLOWED_IMG_FORMATS = frozenset({"JPEG", "PNG", "WEBP", "GIF"})
MAX_FILE_BYTES      = 2 * 1024 * 1024   # 2 MB
MAX_DIMENSION       = 4000              # px per side
MAX_PIXELS          = 4000 * 4000       # 16 MP


# ── Unit-context helpers ──────────────────────────────────────────────────────

def assert_viewer_in_unit(viewer_id: str, unit_id: str) -> None:
    """Abort 403 if the viewer holds no active appointment in unit_id."""
    if get_active_appointment_any_role(viewer_id, unit_id) is None:
        abort(403)


def get_viewer_unit_ids(user_id: str) -> list[str]:
    """Return all unit_ids where the user holds an active appointment."""
    from datetime import datetime, timezone  # noqa: PLC0415
    now = datetime.now(timezone.utc)
    appts = (
        RoleAppointment.query
        .filter(
            RoleAppointment.user_id   == user_id,
            RoleAppointment.status    == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            RoleAppointment.unit_id.isnot(None),
        )
        .all()
    )
    result = []
    for a in appts:
        eff = a.effective_until
        if eff is not None and eff.tzinfo is None:
            from datetime import timezone as _tz  # noqa: PLC0415
            eff = eff.replace(tzinfo=_tz.utc)
        if eff is None or eff > now:
            if a.unit_id not in result:
                result.append(a.unit_id)
    return result


# ── Display-name validation ───────────────────────────────────────────────────

def validate_display_name(raw: str) -> tuple[Optional[str], Optional[str]]:
    """
    Returns (cleaned_value, error_message).
    error_message is None on success.
    """
    value = raw.strip()
    if len(value) < 2:
        return None, "Display name must be at least 2 characters."
    if len(value) > 120:
        return None, "Display name must be 120 characters or fewer."
    return value, None


# ── Profile view sanitisation ─────────────────────────────────────────────────

class _ProfileView:
    """
    A plain-object projection of a profile for template rendering.
    Private fields are set to None for cross-user views.
    """
    __slots__ = (
        "profile_id", "user_id", "unit_id", "display_name",
        "bio", "skills", "skills_list", "interests", "interests_list",
        "portfolio_url", "photo_filename",
        # faculty only
        "department_id",
        "verified_designation", "self_reported_designation",
        "expertise", "expertise_list", "research_interests", "research_list",
        "professional_bio",
        # metadata
        "profile_complete", "is_own_profile",
        "visibility_bio", "visibility_skills", "visibility_interests",
        "visibility_portfolio", "visibility_photo",
        "visibility_expertise", "visibility_research",
        "profile_type",
    )

    def __init__(self):
        for slot in self.__slots__:
            setattr(self, slot, None)


def build_profile_view(profile, viewer_id: str) -> _ProfileView:
    """
    Return a sanitised profile view for a viewer.
    Private fields are excluded (set to None) for non-owners.
    Owner always sees all fields.
    """
    is_own = (profile.user_id == viewer_id)
    v = _ProfileView()
    v.profile_id   = profile.id
    v.user_id      = profile.user_id
    v.unit_id      = profile.unit_id
    v.display_name = profile.display_name
    v.profile_complete = profile.profile_complete
    v.is_own_profile   = is_own
    v.photo_filename   = profile.photo_filename

    if isinstance(profile, StudentProfile):
        v.profile_type = "student"
        _apply_visibility(v, "bio",        profile.bio,          profile.visibility_bio,       is_own)
        _apply_visibility(v, "skills",     profile.skills,       profile.visibility_skills,    is_own)
        _apply_visibility(v, "interests",  profile.interests,    profile.visibility_interests, is_own)
        _apply_visibility(v, "portfolio_url", profile.portfolio_url, profile.visibility_portfolio, is_own)
        if is_own or profile.visibility_photo == ProfileVisibility.UNIT_ONLY:
            v.photo_filename = profile.photo_filename
        else:
            v.photo_filename = None
        v.skills_list    = profile.skills_list    if (is_own or profile.visibility_skills    == ProfileVisibility.UNIT_ONLY) else []
        v.interests_list = profile.interests_list if (is_own or profile.visibility_interests == ProfileVisibility.UNIT_ONLY) else []
        # copy visibility settings for own-profile display (show toggle states)
        v.visibility_bio       = profile.visibility_bio
        v.visibility_skills    = profile.visibility_skills
        v.visibility_interests = profile.visibility_interests
        v.visibility_portfolio = profile.visibility_portfolio
        v.visibility_photo     = profile.visibility_photo

    elif isinstance(profile, FacultyProfile):
        v.profile_type = "faculty"
        v.verified_designation      = profile.verified_designation
        v.self_reported_designation = profile.self_reported_designation
        v.department_id             = getattr(profile, "department_id", None)
        _apply_visibility(v, "professional_bio",   profile.professional_bio,   profile.visibility_bio,       is_own)
        _apply_visibility(v, "expertise",          profile.expertise,          profile.visibility_expertise, is_own)
        _apply_visibility(v, "research_interests", profile.research_interests, profile.visibility_research,  is_own)
        _apply_visibility(v, "portfolio_url",      profile.portfolio_url,      profile.visibility_portfolio, is_own)
        if is_own or profile.visibility_photo == ProfileVisibility.UNIT_ONLY:
            v.photo_filename = profile.photo_filename
        else:
            v.photo_filename = None
        v.expertise_list = profile.expertise_list if (is_own or profile.visibility_expertise == ProfileVisibility.UNIT_ONLY) else []
        v.research_list  = profile.research_list  if (is_own or profile.visibility_research  == ProfileVisibility.UNIT_ONLY) else []
        v.visibility_bio       = profile.visibility_bio
        v.visibility_expertise = profile.visibility_expertise
        v.visibility_research  = profile.visibility_research
        v.visibility_portfolio = profile.visibility_portfolio
        v.visibility_photo     = profile.visibility_photo

    return v


def build_card_view(profile, viewer_id: str) -> _ProfileView:
    """Alias of build_profile_view — same sanitisation, used for discovery cards."""
    return build_profile_view(profile, viewer_id)


def _apply_visibility(view, attr: str, value, vis, is_own: bool) -> None:
    if is_own or vis == ProfileVisibility.UNIT_ONLY:
        setattr(view, attr, value)
    else:
        setattr(view, attr, None)


# ── Student profile create / upsert ──────────────────────────────────────────

def upsert_student_profile(
    user_id: str,
    unit_id: str,
    display_name: str,
    bio: Optional[str] = None,
    skills: Optional[str] = None,
    interests: Optional[str] = None,
    portfolio_url: Optional[str] = None,
) -> StudentProfile:
    """
    Insert or update the StudentProfile for this user.
    Sets profile_complete = True on success.
    Raises ValueError on validation failure.
    """
    name, err = validate_display_name(display_name)
    if err:
        raise ValueError(err)

    existing = StudentProfile.query.filter_by(user_id=user_id).first()
    if existing is not None:
        existing.display_name  = name
        existing.bio           = _clean_text(bio)
        existing.skills        = _clean_csv(skills)
        existing.interests     = _clean_csv(interests)
        existing.portfolio_url = _clean_url(portfolio_url)
        existing.profile_complete = True
        db.session.commit()
        return existing
    else:
        profile = StudentProfile(
            user_id       = user_id,
            unit_id       = unit_id,
            display_name  = name,
            bio           = _clean_text(bio),
            skills        = _clean_csv(skills),
            interests     = _clean_csv(interests),
            portfolio_url = _clean_url(portfolio_url),
            profile_complete = True,
        )
        db.session.add(profile)
        db.session.commit()
        return profile


# ── Faculty profile create / upsert ──────────────────────────────────────────

def upsert_faculty_profile(
    user_id: str,
    unit_id: str,
    display_name: str,
    expertise: Optional[str] = None,
    research_interests: Optional[str] = None,
    professional_bio: Optional[str] = None,
    portfolio_url: Optional[str] = None,
    self_reported_designation: Optional[str] = None,
) -> FacultyProfile:
    """
    Insert or update the FacultyProfile for (user_id, unit_id).
    verified_designation is populated from FacultyRegistry on INSERT only.
    Raises ValueError on validation failure.
    """
    name, err = validate_display_name(display_name)
    if err:
        raise ValueError(err)

    existing = FacultyProfile.query.filter_by(user_id=user_id, unit_id=unit_id).first()
    if existing is not None:
        existing.display_name              = name
        existing.expertise                 = _clean_csv(expertise)
        existing.research_interests        = _clean_csv(research_interests)
        existing.professional_bio          = _clean_text(professional_bio)
        existing.portfolio_url             = _clean_url(portfolio_url)
        existing.self_reported_designation = _clean_text(self_reported_designation, max_len=120)
        existing.profile_complete          = True
        db.session.commit()
        return existing
    else:
        # Populate verified_designation from FacultyRegistry if available
        from ..models.registry import FacultyRegistry  # noqa: PLC0415
        reg = FacultyRegistry.query.filter_by(
            linked_user_id=user_id, unit_id=unit_id
        ).first()
        profile = FacultyProfile(
            user_id                    = user_id,
            unit_id                    = unit_id,
            department_id              = reg.department_id if reg else None,
            verified_designation       = reg.designation   if reg else None,
            display_name               = name,
            expertise                  = _clean_csv(expertise),
            research_interests         = _clean_csv(research_interests),
            professional_bio           = _clean_text(professional_bio),
            portfolio_url              = _clean_url(portfolio_url),
            self_reported_designation  = _clean_text(self_reported_designation, max_len=120),
            profile_complete           = True,
        )
        db.session.add(profile)
        db.session.commit()
        return profile


# ── Photo validation + storage ────────────────────────────────────────────────

def validate_and_process_image(file_storage) -> bytes:
    """
    Validate and re-encode an uploaded profile photo using Pillow.
    Returns safe JPEG bytes.
    Raises ValueError with a user-safe message on failure.
    Does NOT modify any global Pillow or warnings state — concurrent-safe.
    """
    from PIL import Image, UnidentifiedImageError  # noqa: PLC0415
    # DecompressionBombError lives on Image in Pillow 10+
    _DecompError = getattr(Image, "DecompressionBombError", Exception)

    raw = file_storage.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("Photo must be under 2 MB.")

    buf = io.BytesIO(raw)

    # --- Step 1: header-only probe (lazy open) ---
    try:
        probe = Image.open(buf)
        fmt   = probe.format
        width, height = probe.size
    except _DecompError:
        raise ValueError("Image exceeds the safe pixel limit.")
    except UnidentifiedImageError:
        raise ValueError("File is not a recognised image format.")
    except OSError:
        raise ValueError("Image file is corrupted or incomplete.")

    # --- Step 2: explicit dimension/pixel checks before full decode ---
    if fmt not in ALLOWED_IMG_FORMATS:
        raise ValueError("Unsupported format. Upload a JPEG, PNG, WebP, or GIF.")
    if width > MAX_DIMENSION or height > MAX_DIMENSION:
        raise ValueError(f"Image must not exceed {MAX_DIMENSION}×{MAX_DIMENSION} pixels.")
    if width * height > MAX_PIXELS:
        raise ValueError("Image has too many pixels.")

    # --- Step 3: full decode ---
    buf.seek(0)
    try:
        img = Image.open(buf)
        img.load()
    except _DecompError:
        raise ValueError("Image exceeds the safe pixel limit.")
    except OSError:
        raise ValueError("Image could not be fully decoded.")

    # --- Step 4: re-encode to JPEG, strip all metadata ---
    out = io.BytesIO()
    img.convert("RGB").save(out, format="JPEG", quality=85, optimize=True)
    return out.getvalue()


def save_profile_photo(image_bytes: bytes) -> str:
    """Write validated image bytes to disk. Returns the safe filename."""
    upload_folder = current_app.config.get("UPLOAD_FOLDER", "uploads")
    subdir = os.path.join(upload_folder, "profile_photos")
    os.makedirs(subdir, exist_ok=True)
    filename = f"{uuid.uuid4()}.jpg"
    filepath = os.path.join(subdir, filename)
    with open(filepath, "wb") as fh:
        fh.write(image_bytes)
    return filename


def replace_profile_photo(profile, image_bytes: bytes) -> str:
    """
    Replace the profile photo.
    Ordering per approved plan §6:
      1. Write new file to disk
      2. Update profile.photo_filename + commit
      3. Attempt to delete old file (log failure, do not raise)
    """
    new_filename = save_profile_photo(image_bytes)
    old_filename = profile.photo_filename
    profile.photo_filename = new_filename
    db.session.commit()
    if old_filename:
        _try_delete_photo(old_filename)
    return new_filename


def delete_profile_photo(profile) -> None:
    """Remove photo from disk and clear photo_filename on the profile."""
    old_filename = profile.photo_filename
    if old_filename:
        profile.photo_filename = None
        db.session.commit()
        _try_delete_photo(old_filename)


def _try_delete_photo(filename: str) -> None:
    upload_folder = current_app.config.get("UPLOAD_FOLDER", "uploads")
    filepath = os.path.join(upload_folder, "profile_photos", filename)
    try:
        os.remove(filepath)
    except OSError as exc:
        logger.warning("Could not delete old profile photo %s: %s", filename, exc)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _clean_text(val: Optional[str], max_len: int = 2000) -> Optional[str]:
    if not val:
        return None
    cleaned = val.strip()
    return cleaned[:max_len] if cleaned else None


def _clean_csv(val: Optional[str], max_len: int = 500) -> Optional[str]:
    if not val:
        return None
    # Normalise: split, strip, rejoin
    parts = [p.strip() for p in val.split(",") if p.strip()]
    result = ", ".join(parts)
    return result[:max_len] if result else None


def _clean_url(val: Optional[str]) -> Optional[str]:
    if not val:
        return None
    url = val.strip()
    if not url:
        return None
    if len(url) > 500:
        return None
    # Must start with http:// or https://
    if not re.match(r"^https?://", url, re.IGNORECASE):
        return None
    return url
