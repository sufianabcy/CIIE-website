from allauth.account.forms import AddEmailForm as AllauthAddEmailForm
from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone

from .fields import NameField, PhoneField
from .finder import clean_id, kl_email_for, taken_by
from .models import Person, is_kl_id, normalise_email, student_id_from_kl_email
from .services import (
    CannotOpen,
    OnlyWrittenDown,
    account_to_open,
    keep_main_email,
    save_password,
)


class SignInForm(forms.Form):
    """The first door: any email or ID of theirs, and a password."""

    login = forms.CharField(
        label="Email, KL ID, employee ID or login ID", max_length=254,
        widget=forms.TextInput(attrs={"autocomplete": "username", "autocapitalize": "none", "spellcheck": "false"}),
    )
    password = forms.CharField(
        label="Password", max_length=128, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )


class CodeForm(forms.Form):
    """The second door: an email, for someone new or a forgotten password. A code goes to it."""

    email = forms.CharField(
        label="Your email", max_length=254, help_text="From KL? Type your KL email or KL ID.",
        widget=forms.TextInput(attrs={"autocomplete": "email", "inputmode": "email", "autocapitalize": "none", "spellcheck": "false"}),
    )
    not_them = forms.BooleanField(required=False)  # "That isn't me", after the notice of an email saved for someone
    saved_for_someone = False  # the page shows that notice

    def clean_email(self):
        typed = clean_id(self.cleaned_data["email"])
        email = kl_email_for(typed) if is_kl_id(typed) else normalise_email(typed)
        try:
            validate_email(email)
        except ValidationError:
            raise ValidationError("Type your whole email, like you@example.com, or your KL ID.") from None
        return email

    def clean(self):
        if email := self.cleaned_data.get("email"):
            try:
                account_to_open(email, not_them=self.cleaned_data["not_them"])
            except OnlyWrittenDown as why:
                self.saved_for_someone = True
                self.add_error(None, str(why))
            except CannotOpen as why:
                self.add_error("email", str(why))


class NewPasswordForm(forms.Form):
    """A password they choose themselves. They type it once, and the Show button is there to check it."""

    saved = "Password saved. Use it next time you sign in."
    password = forms.CharField(
        label="New password", max_length=128, strip=False,
        help_text="At least 8 characters. Not a common one, and not only numbers.",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password", "minlength": 8}),
    )

    def __init__(self, person, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.person = person

    def clean_password(self):
        validate_password(self.cleaned_data["password"], self.person)
        return self.cleaned_data["password"]

    def save(self):
        save_password(self.person, self.cleaned_data["password"])


class NewAccountForm(NewPasswordForm):
    """The last page for someone new: their name, whether they are a student or faculty, and a password."""

    saved = "Your account is ready. Next time, sign in with your email and your password."
    full_name = NameField(help_text="Your full name. For students, it goes on certificates.")
    role = forms.ChoiceField(label="Student or faculty?", choices=Person.Kind.choices, widget=forms.RadioSelect)
    field_order = ("full_name", "role", "password")

    def __init__(self, person, *args, **kwargs):
        super().__init__(person, *args, **kwargs)
        self.fields["password"].label = "Choose a password"
        if person.source != Person.Source.SIGNUP or student_id_from_kl_email(person.email):
            del self.fields["role"]  # the organisers said so when they added them, or the KL ID in the email does

    def save(self):
        self.person.full_name = self.cleaned_data["full_name"]
        super().save()


class ChangePasswordForm(NewPasswordForm):
    """A new password for someone who knows the one they have."""

    current = forms.CharField(
        label="The password you have now", max_length=128, strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
    field_order = ("current", "password")

    def clean_current(self):
        if not self.person.check_password(self.cleaned_data["current"]):
            raise ValidationError("That isn't the password you have now.")
        return self.cleaned_data["current"]


class AddEmailForm(AllauthAddEmailForm):
    """Another address for your own account, such as your KL email. Never one that belongs to a different account."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].help_text = "Do you study or teach at KL? Add your KL email and you count as KL."

    def clean_email(self):
        if taken_by("email", self.cleaned_data["email"], besides=self.user):
            raise forms.ValidationError("This email belongs to another account, maybe one the organisers made for you. "
                                        "To use that one, sign out and get a code to this email on the sign-in page.")
        return super().clean_email()

    def save(self, request):
        keep_main_email(self.user)
        return super().save(request)


class ProfileForm(forms.ModelForm):
    """Their details: a student's, or the shorter list for faculty. The organisers get them with every event."""

    full_name = NameField(help_text="As it should appear on certificates.")
    phone = PhoneField(help_text="Only the event team sees it.")

    class Meta:
        model = Person
        fields = ("full_name", "phone", "institution", "branch", "year_of_study", "designation")
        labels = {"institution": "College", "year_of_study": "Year of study"}
        widgets = {"institution": forms.TextInput(attrs={"autocomplete": "organization"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        person = self.instance
        if person.kind == Person.Kind.FACULTY or person.faculty_pending:
            unasked, needed = ("institution", "year_of_study"), ("branch",)
            self.fields["full_name"].help_text = ""
            self.fields["branch"].label = "Department"
        else:
            unasked = ("designation",)
            needed = ("institution", "branch", "year_of_study") if person.is_kl_verified else ("institution",)
            if person.is_kl_verified and not person.institution:
                self.initial["institution"] = "KL University"
        for name in unasked:
            del self.fields[name]
        for name in needed:
            self.fields[name].required = True

    def save(self, commit=True):
        self.instance.profile_completed_at = self.instance.profile_completed_at or timezone.now()
        return super().save(commit)
