from allauth.account.forms import AddEmailForm as AllauthAddEmailForm
from allauth.account.forms import ResetPasswordForm
from django import forms

from .finder import taken_by
from .models import Person, normalise_email
from .services import CannotOpen, account_to_open, expect_code, keep_main_email


class SignInForm(forms.Form):
    """Existing accounts: any email or ID of theirs, and a password. No code."""

    login = forms.CharField(
        label="Email or ID", max_length=254, help_text="Your email, KL ID, employee ID, or the login ID from the organisers.",
        widget=forms.TextInput(
            attrs={"class": "form-control form-control-lg", "autocomplete": "username", "autofocus": True, "autocapitalize": "none",
                   "spellcheck": "false", "placeholder": "you@example.com"}
        ),
    )
    password = forms.CharField(
        label="Password", max_length=128, strip=False,
        widget=forms.PasswordInput(attrs={"class": "form-control form-control-lg", "autocomplete": "current-password"}),
    )
    next = forms.CharField(required=False, widget=forms.HiddenInput)


class RegisterForm(forms.Form):
    """New accounts: just the email first. A code goes to it; the password and details come after."""

    email = forms.EmailField(
        label="Your email",
        widget=forms.EmailInput(
            attrs={"autocomplete": "email", "autofocus": True, "placeholder": "you@example.com", "class": "form-control form-control-lg"}
        ),
    )
    new_account = forms.BooleanField(required=False, widget=forms.HiddenInput)  # "Not me": see the listed notice
    next = forms.CharField(required=False, widget=forms.HiddenInput)
    listed = False  # this email is only written down for someone who signs in with another one: the page says so


class SendCodeForm(ResetPasswordForm):
    """The email a code goes to, to set a password: "Forgot password", and registering when the organisers added you."""

    def clean_email(self):
        email = normalise_email(self.cleaned_data["email"])
        try:
            self.users = [account_to_open(email)]
        except CannotOpen as why:
            raise forms.ValidationError(str(why)) from None
        return email

    def save(self, request, **kwargs):
        expect_code(self.users[0], self.cleaned_data["email"])
        return super().save(request, **kwargs)


class AddEmailForm(AllauthAddEmailForm):
    """Another address for your own account, such as your KL email. Never one that belongs to a different account."""

    def clean_email(self):
        if taken_by("email", self.cleaned_data["email"], besides=self.user):
            raise forms.ValidationError("This email belongs to another account, maybe one the organisers made for you. "
                                        "To use that one, sign out and choose New registration with this email.")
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
