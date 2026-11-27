from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.db import transaction
from django.utils import timezone
from datetime import timedelta
from Administrador.models import Libros, Prestamos, Reservas
from .forms import RegistroUsuarioForm, EditarPerfilForm
from .models import PerfilUsuario


def registrar_usuario(request):
    if request.method == 'POST':
        form = RegistroUsuarioForm(request.POST)
        if form.is_valid():
            password = form.cleaned_data['password']
            confirm_password = form.cleaned_data['confirm_password']
            if password != confirm_password:
                form.add_error('confirm_password', 'Las contraseñas no coinciden.')
            else:
                with transaction.atomic():
                    user = form.save(commit=False)
                    user.set_password(password)
                    user.save()
                    PerfilUsuario.objects.create(
                        usuario=user,
                        nombre=f"{user.first_name} {user.last_name}".strip() or user.username,
                        email=user.email,
                        alias=user.username,
                        telefono='',
                        direccion=''
                    )
                messages.success(request, 'Tu cuenta fue creada. Ya podés iniciar sesión.')
                return redirect('login')
    else:
        form = RegistroUsuarioForm()
    return render(request, 'Usuario/registro.html', {'form': form})


def login_usuario(request):
    if request.user.is_authenticated:
        return redirect('index_usuario')

    error_login = None

    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)

        if form.is_valid():
            user = form.get_user()

            if not user.is_active:
                error_login = 'La cuenta está desactivada.'

            elif user.is_staff or user.is_superuser or not PerfilUsuario.objects.filter(usuario=user).exists():
                error_login = 'Acceso denegado: Esta cuenta no posee permisos de usuario.'

            else:
                login(request, user)
                messages.success(request, f'Bienvenido/a {user.username}.')
                next_url = request.GET.get('next') or request.POST.get('next')
                return redirect(next_url or 'index_usuario')

        else:
            error_login = 'Usuario o contraseña incorrectos.'

    else:
        form = AuthenticationForm()

    return render(request, 'Usuario/login.html', {
        'form': form,
        'error_login': error_login,
    })

@login_required
def perfil_usuario(request):
    perfil, creado = PerfilUsuario.objects.get_or_create(
        usuario=request.user,
        defaults={
            'nombre': request.user.get_full_name() or request.user.username,
            'email': request.user.email or f"{request.user.username}@sin-correo.local",
            'alias': request.user.username,
            'telefono': '',
            'direccion': '',
        }
    )
    if request.method == 'POST':
        form = EditarPerfilForm(request.POST, instance=perfil)
        if form.is_valid():
            perfil = form.save(commit=False)
            perfil.nombre = request.user.get_full_name() or request.user.username
            perfil.email = request.user.email
            perfil.save()
            messages.success(request, 'Tu perfil fue actualizado correctamente.')
            return redirect('usuario_perfil')
    else:
        form = EditarPerfilForm(instance=perfil)
    return render(request, 'Usuario/perfil.html', {
        'form': form,
        'perfil': perfil,
        'usuario': request.user,
    })


@require_POST
@login_required
def logout_view(request):
    logout(request)
    messages.info(request, 'Has cerrado sesión correctamente.')
    return redirect('index')


def index_usuario(request):
    return render(request, 'Usuario/index_usuario.html')


def catalogo_usuario(request):
    libros = list(Libros.objects.all().order_by('titulo_libro'))
    for libro in libros:
        prestamo_activo = Prestamos.objects.filter(
            libro=libro, fecha_devolucion__isnull=True, fecha_devolucion_real__isnull=True
        ).exists()
        libro.disponible_catalogo = libro.disponibilidad and not prestamo_activo
    categorias = (
        Libros.objects.exclude(genero_categoria__exact='')
        .values_list('genero_categoria', flat=True).distinct().order_by('genero_categoria')
    )
    return render(request, 'Usuario/catalogo.html', {
        'libros': libros,
        'categorias': categorias,
    })


def detalle_libro_usuario(request, id):
    libro = get_object_or_404(Libros, pk=id)
    reserva_propia = None
    prestamo_activo = Prestamos.objects.filter(
        libro=libro, fecha_devolucion__isnull=True, fecha_devolucion_real__isnull=True
    ).exists()
    libro.disponible_catalogo = libro.disponibilidad and not prestamo_activo
    if request.user.is_authenticated:
        perfil = PerfilUsuario.objects.filter(usuario=request.user).first()
        if perfil:
            reserva_propia = Reservas.objects.filter(
                usuario=perfil, libro=libro, estado__in=['pendiente', 'disponible']
            ).first()
    return render(request, 'Usuario/detalle_libro_db.html', {
        'libro': libro, 'reserva_propia': reserva_propia
    })


def _obtener_perfil_lector(user):
    perfil, _ = PerfilUsuario.objects.get_or_create(
        usuario=user,
        defaults={
            'nombre': user.get_full_name() or user.username,
            'email': user.email or f'{user.username}@sin-correo.local',
            'alias': user.username,
            'telefono': '',
            'direccion': '',
        }
    )
    return perfil


@login_required
@require_POST
def solicitar_prestamo(request, id):
    with transaction.atomic():
        libro = get_object_or_404(Libros.objects.select_for_update(), pk=id)
        perfil = _obtener_perfil_lector(request.user)
        prestamo_activo = Prestamos.objects.filter(
            libro=libro, fecha_devolucion__isnull=True, fecha_devolucion_real__isnull=True
        ).exists()
        if not libro.disponibilidad or prestamo_activo:
            messages.warning(request, 'Este libro no está disponible para préstamo. Podés reservarlo.')
            return redirect('usuario_catalogo')

        Prestamos.objects.create(
            usuario=perfil,
            libro=libro,
            fecha_prestamo=timezone.localdate(),
            fecha_devolucion_prevista=timezone.localdate() + timedelta(days=14),
        )
        libro.disponibilidad = False
        libro.save(update_fields=['disponibilidad'])

    messages.success(request, f'Se registró tu solicitud de préstamo de "{libro.titulo_libro}".')
    return redirect('usuario_prestamos')


@login_required
@require_POST
def reservar_libro(request, id):
    with transaction.atomic():
        libro = get_object_or_404(Libros.objects.select_for_update(), pk=id)
        perfil = _obtener_perfil_lector(request.user)
        prestamo_activo = Prestamos.objects.filter(
            libro=libro, fecha_devolucion__isnull=True, fecha_devolucion_real__isnull=True
        ).exists()
        if libro.disponibilidad and not prestamo_activo:
            messages.info(request, 'El libro está disponible. Podés solicitar el préstamo directamente.')
            return redirect('usuario_catalogo')
        reserva_existente = Reservas.objects.filter(
            usuario=perfil, libro=libro, estado__in=['pendiente', 'disponible']
        ).first()
        if reserva_existente:
            messages.info(request, 'Ya tenés una reserva activa para este libro.')
        else:
            Reservas.objects.create(usuario=perfil, libro=libro, estado='pendiente')
            messages.success(request, f'Tu reserva de "{libro.titulo_libro}" quedó registrada.')
    return redirect('usuario_prestamos')


@login_required
@require_POST
def cancelar_reserva(request, id):
    reserva = get_object_or_404(
        Reservas, pk=id, usuario__usuario=request.user, estado__in=['pendiente', 'disponible']
    )
    libro = reserva.libro
    reserva.estado = 'cancelada'
    reserva.save(update_fields=['estado'])
    _sincronizar_disponibilidad(libro)
    messages.info(request, f'Cancelaste la reserva de "{libro.titulo_libro}".')
    return redirect('usuario_prestamos')


@login_required
@require_POST
def retirar_reserva(request, id):
    with transaction.atomic():
        reserva = get_object_or_404(
            Reservas.objects.select_for_update().select_related('libro', 'usuario'),
            pk=id, usuario__usuario=request.user, estado='disponible'
        )
        libro = Libros.objects.select_for_update().get(pk=reserva.libro_id)
        perfil = _obtener_perfil_lector(request.user)
        Prestamos.objects.create(
            usuario=perfil, libro=libro, fecha_prestamo=timezone.localdate(),
            fecha_devolucion_prevista=timezone.localdate() + timedelta(days=14),
        )
        reserva.estado = 'retirada'
        reserva.save(update_fields=['estado'])
        libro.disponibilidad = False
        libro.save(update_fields=['disponibilidad'])
    messages.success(request, f'La reserva de "{libro.titulo_libro}" se convirtió en préstamo.')
    return redirect('usuario_prestamos')


def _sincronizar_disponibilidad(libro):
    prestamo_activo = Prestamos.objects.filter(
        libro=libro, fecha_devolucion__isnull=True, fecha_devolucion_real__isnull=True
    ).exists()
    if prestamo_activo:
        libro.disponibilidad = False
        libro.save(update_fields=['disponibilidad'])
        return

    siguiente_reserva = Reservas.objects.filter(libro=libro, estado='pendiente').order_by('fecha_reserva', 'id').first()
    if siguiente_reserva:
        siguiente_reserva.estado = 'disponible'
        siguiente_reserva.save(update_fields=['estado'])
        libro.disponibilidad = False
    else:
        libro.disponibilidad = True
    libro.save(update_fields=['disponibilidad'])


@login_required
def prestamos_usuario(request):
    perfil = _obtener_perfil_lector(request.user)
    prestamos = Prestamos.objects.filter(
        usuario=perfil, fecha_devolucion__isnull=True, fecha_devolucion_real__isnull=True
    ).select_related('libro').order_by('-fecha_prestamo')
    reservas = Reservas.objects.filter(
        usuario=perfil, estado__in=['pendiente', 'disponible']
    ).select_related('libro').order_by('fecha_reserva')
    return render(request, 'Usuario/prestamos.html', {
        'prestamos': prestamos, 'reservas': reservas
    })


@login_required
def historial_usuario(request):
    perfil = _obtener_perfil_lector(request.user)
    prestamos = Prestamos.objects.filter(
        usuario=perfil
    ).select_related('libro').order_by('-fecha_prestamo')
    return render(request, 'Usuario/historial.html', {'prestamos': prestamos})


def comunidad_usuario(request):
    return render(request, 'Usuario/comunidad.html')
