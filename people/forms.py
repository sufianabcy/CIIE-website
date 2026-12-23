from allauth.account.forms import AddEmailForm as AllauthAddEmailForm
from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .finder import clean_id, kl_email_for, taken_by
from .models import Person, is_kl_id, normalise_email
from .services import CannotOpen, OnlyWrittenDown, account_to_open, keep_main_email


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

    def clean_email(self):
        if taken_by("email", self.cleaned_data["email"], besides=self.user):
            raise forms.ValidationError("This email belongs to another account, maybe one the organisers made for you. "
                                        "To use that one, sign out and get a code to this email on the sign-in page.")
        return super().clean_email()

    def save(self, request):
        keep_main_email(self.user)
        return super().save(request)


class ProfileForm(forms.ModelForm):
    class Meta:
        model = Person
        fields = ["full_name", "phone", "institution", "branch", "year_of_study", "designation"]
        labels = {
            "full_name": "Your name, as it should appear on certificates",
            "phone": "Phone number",
            "institution": "College or institution",
            "branch": "Branch or department",
            "year_of_study": "Year of study",
        }
        help_texts = {"phone": "Only the event team sees it."}
        widgets = {
            "full_name": forms.TextInput(attrs={"autocomplete": "name"}),
            "phone": forms.TextInput(attrs={"autocomplete": "tel", "inputmode": "tel"}),
            "institution": forms.TextInput(attrs={"autocomplete": "organization"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.kind == Person.Kind.FACULTY or self.instance.faculty_pending:
            # Faculty: name, department and phone only. College and year are student details (kept, not asked).
            for name in ("institution", "year_of_study"):
                del self.fields[name]
            self.fields["designation"].label = "Designation"
            self.fields["full_name"].label = "Name"
            self.fields["full_name"].help_text = "Your full name"
            self.fields["branch"].label = "Department"
            for name in ("full_name", "phone", "branch"):
                self.fields[name].required = True
            for field in self.fields.values():
                field.widget.attrs.setdefault("class", "form-control")
            return
        del self.fields["designation"]  # a faculty detail
        for name in ("full_name", "phone", "institution"):
            self.fields[name].required = True
        if self.instance.is_kl_verified:
            if not self.instance.institution:
                self.initial["institution"] = "KL University"
            self.fields["branch"].required = True
            self.fields["year_of_study"].required = True
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")

    def clean_full_name(self):
        name = " ".join(self.cleaned_data["full_name"].split())
        if len(name) < 2:
            raise forms.ValidationError("Please enter your full name.")
        return name

    def clean_phone(self):
        phone = self.cleaned_data["phone"].strip()
        digits = "".join(ch for ch in phone if ch.isdigit())
        if not 10 <= len(digits) <= 15:
            raise forms.ValidationError("Enter a phone number with 10 to 15 digits.")
        return phone
