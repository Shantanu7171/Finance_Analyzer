from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.contrib.auth import views as auth_views
from django.shortcuts import redirect, render
from rest_framework import generics, permissions
from rest_framework_simplejwt.views import TokenObtainPairView

from finance_ai.ratelimit import is_rate_limited
from .forms import CustomUserCreationForm
from .serializers import CustomTokenObtainPairSerializer, RegisterSerializer, UserSerializer

User = get_user_model()


class RegisterView(generics.CreateAPIView):
    queryset = User.objects.all()
    permission_classes = (permissions.AllowAny,)
    serializer_class = RegisterSerializer


class LoginAPIView(TokenObtainPairView):
    serializer_class = CustomTokenObtainPairSerializer
    throttle_scope = 'login'


class ProfileView(generics.RetrieveAPIView):
    permission_classes = (permissions.IsAuthenticated,)
    serializer_class = UserSerializer

    def get_object(self):
        return self.request.user


class RateLimitedLoginView(auth_views.LoginView):
    def post(self, request, *args, **kwargs):
        limit, window = getattr(settings, 'UI_LOGIN_RATE_LIMIT', (5, 60))
        blocked, retry_after = is_rate_limited(request, 'ui-login', limit, window, key_by_user=False)
        if blocked:
            form = self.get_form()
            response = self.render_to_response(
                self.get_context_data(
                    form=form,
                    rate_limit_error='Too many login attempts. Please wait a moment and try again.',
                ),
                status=429,
            )
            response['Retry-After'] = str(retry_after)
            return response
        return super().post(request, *args, **kwargs)


def register_view(request):
    if request.method == 'POST':
        form = CustomUserCreationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            return redirect('/')
    else:
        form = CustomUserCreationForm()
    return render(request, 'registration/register.html', {'form': form})
