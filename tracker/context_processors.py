from django.utils import timezone

from .forms import InteractionForm


def quick_interaction(request):
    if not request.user.is_authenticated:
        return {}
    form = InteractionForm(
        initial={"occurred_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M")}
    )
    return {"quick_interaction_form": form}
