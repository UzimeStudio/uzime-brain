from .models import LendingError, Member

MEMBERS = {
    'm1': Member('m1', 'Ada'),
    'm2': Member('m2', 'Grace'),
    'm3': Member('m3', 'Linus', active=False),
}


def require_active(member_id):
    member = MEMBERS.get(member_id)
    if member is None:
        raise LendingError(f'unknown member {member_id}')
    if not member.active:
        raise LendingError(f'member {member_id} is not active')
    return member
