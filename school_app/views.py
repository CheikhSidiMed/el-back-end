from django.shortcuts import render
from django.http import HttpResponse
from rest_framework import viewsets
from rest_framework.response import Response
from .models import SchoolNotification, LibraryCategory, LibraryBook, Branche, Classe, Niveau, Agent, Receipt, SalaryPayment, ReceiptPayment, PaiementTransations, Exam, AbsElmhdara, Job, Inscription, Garant, GarantPaiement, Employee, Transaction, Etudiant, Mois, Paiement, BankAccount, Receipt, ReceiptPayment, Utilisateur, Activity, AcademicYear, MonthlyReport, DailyAbsence, StudentFixedAbsence, AccountCategory, Account, Permission, Suspension, AbsenceActivity, Competition, Tasfiya, Juge, EvaluationResult, EvaluationPeriod, EvaluationMonthResult, Participant, Evaluation, CompetitionLevel, EtudiantCertified, QuarterlyReport, Attestation, ExitCertificate, DeliveryReceipt, DeliveryPeriod, PushSubscription, TehejiReport, StudentClassHistory
from .serializers import *
from rest_framework_simplejwt.views import TokenObtainPairView
from django.db import transaction
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import api_view, permission_classes, action

from calendar import monthrange
from collections import defaultdict
from .contract_pdf import generate_contract_pdf
from rest_framework.views import APIView
from dateutil.relativedelta import relativedelta

from rest_framework import viewsets
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import generics

from django.utils import timezone
from datetime import date, datetime

from calendar import monthrange
from decimal import Decimal
from rest_framework import status

from django.dispatch import receiver
from django.db.models.signals import post_save, pre_save, post_delete
from django.conf import settings
import json, threading
from .pagination import EtudiantPagination, AgentPagination
from rest_framework import filters
from django.db import transaction as db_transaction
from .filters import UtilisateurFilter
from rest_framework.permissions import AllowAny, IsAdminUser
from rest_framework.throttling import ScopedRateThrottle
from rest_framework import parsers
import django_filters
from django.db import models

from django.db.models import Q, F, Avg, Sum, Case, When, Count, Value, DecimalField, CharField, Prefetch
from django.db.models.functions import Coalesce

MONTHS_AR_REVERSE = {
    "يناير": 1,
    "فبراير": 2,
    "مارس": 3,
    "أبريل": 4,
    "مايو": 5,
    "يونيو": 6,
    "يوليو": 7,
    "أغسطس": 8,
    "سبتمبر": 9,
    "أكتوبر": 10,
    "نوفمبر": 11,
    "ديسمبر": 12,
}

MONTHS_AR = {
    1: "يناير",
    2: "فبراير",
    3: "مارس",
    4: "أبريل",
    5: "مايو",
    6: "يونيو",
    7: "يوليو",
    8: "أغسطس",
    9: "سبتمبر",
    10: "أكتوبر",
    11: "نوفمبر",
    12: "ديسمبر",
}

ARABIC_MONTHS = [
    "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
    "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"
]

QUARTER_MONTHS = {
    'Q1': ['أكتوبر', 'نوفمبر', 'ديسمبر'],
    'Q2': ['يناير', 'فبراير', 'مارس'],
    'Q3': ['أبريل', 'مايو', 'يونيو'],
    'Q4': ['يوليو', 'أغسطس', 'سبتمبر'],
}

def safe_float(value):
    try:
        return float(str(value).replace(',', '.'))
    except:
        return 0.0

def calc_score(e):
    return round(
        e.personality +
        e.voice +
        e.performance +
        e.memorization,
        2
    )

def convert_months_to_ar(months_str):
    if not months_str:
        return ""

    months = [int(m.strip()) for m in months_str.split(",")]
    return "، ".join(MONTHS_AR.get(m, "") for m in months)

def convert_months_to_ar_m(months):
    if not months:
        return ""

    if isinstance(months, int):
        return MONTHS_AR.get(months, "")

    months_list = [int(m.strip()) for m in str(months).split(",")]
    return "، ".join(MONTHS_AR.get(m, "") for m in months_list)

def format_progress(progress_thmn):
    if progress_thmn is None:
        return "0"

    progress_thmn = float(str(progress_thmn).replace(',', '.'))

    negative = progress_thmn < 0
    abs_val = abs(progress_thmn)

    max_thmn = 60 * 8  # 60 hizb = 480 thmn
    abs_val = min(abs_val, max_thmn)

    ahzab = int(abs_val // 8)
    thmn = abs_val % 8

    parts = []

    if ahzab:
        parts.append("حزب" if ahzab == 1 else f"{ahzab} حزب")

    if thmn != 0:
        parts.append(f"{thmn:.10g} ثمن")

    result = " و ".join(parts) if parts else "0"
    return f"-{result}" if negative else result
    

def get_previous_academic_year(year_str):
    try:
        start, end = year_str.split('-')
        return f"{int(start)-1}-{int(end)-1}"
    except:
        return year_str

#  Helper: previous month + academic year (academic year starts in October)
def get_previous_month_and_year(month, year):
    month_num = MONTHS_AR_REVERSE.get(month)

    # October is the first month of the academic year → prev is September of previous year
    if month_num == 10:
        return MONTHS_AR[9], get_previous_academic_year(year)

    # January → December is in the SAME academic year (not the previous one)
    if month_num == 1:
        return MONTHS_AR[12], year

    return MONTHS_AR[month_num - 1], year

def calculate_progress(current, previous):
    current_ahzab = float(current.ahzab or 0)
    current_thmn = float(current.thmn or 0)

    # STOP condition: already reached 60 hizb
    if current_ahzab >= 60 or (current_ahzab <= 0 and current_thmn <= 0):
        return current.progress

    current_total = (current_ahzab * 8) + current_thmn
    prev_total = (
        (float(previous.ahzab or 0) * 8) + float(previous.thmn or 0)
        if previous else 0
    )

    progress = current_total - prev_total

    # CAP (allow negative — student went backwards)
    max_progress = 60 * 8
    progress = min(progress, max_progress)

    return format_progress(progress)

def parse_progress(progress_str):
    if not progress_str:
        return 0

    try:
        # extract number
        value = int(progress_str.split()[0])
        return value
    except:
        return 0

def get_cumulative_income(report, last_income):
    ahzab = int(report.ahzab or 0)
    thmn = int(report.thmn or 0)

    if ahzab >= 60:
        return parse_progress(report.progress) if report.progress else last_income

    return (ahzab * 8) + thmn

class SchoolNotificationViewSet(viewsets.ModelViewSet):
    queryset = SchoolNotification.objects.all()
    serializer_class = SchoolNotificationSerializer
    parser_classes = [parsers.MultiPartParser, parsers.FormParser, parsers.JSONParser]

    @action(detail=False, methods=['get'], url_path='today')
    def today(self, request):
        from datetime import date
        today = date.today()
        qs = SchoolNotification.objects.filter(is_active=True)
        # instant: show on the day they were created
        instant = qs.filter(notification_type='instant', created_at__date=today)
        # monthly_day: show every month on that day number
        monthly = qs.filter(notification_type='monthly_day', day_of_month=today.day)
        combined = (instant | monthly).distinct()
        return Response(self.get_serializer(combined, many=True).data)


class LibraryCategoryViewSet(viewsets.ModelViewSet):
    queryset = LibraryCategory.objects.all()
    serializer_class = LibraryCategorySerializer


class LibraryBookViewSet(viewsets.ModelViewSet):
    queryset = LibraryBook.objects.all()
    serializer_class = LibraryBookSerializer
    parser_classes = [parsers.MultiPartParser, parsers.FormParser, parsers.JSONParser]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class BrancheViewSet(viewsets.ModelViewSet):
    serializer_class = BrancheSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user

        # admin général
        if user.role and user.role.title == 'admin_g':
            queryset = Branche.objects.all()

        elif hasattr(user, 'branches') and user.branches.exists():
            queryset = user.branches.all()

        elif hasattr(user, 'branche') and user.branche:
            queryset = Branche.objects.filter(id=user.branche.id)

        elif getattr(user, 'agent_profile', None) is not None:
            branch_ids = Etudiant.objects.filter(
                agent=user.agent_profile, is_inscrire=1
            ).values_list('branche_id', flat=True).distinct()
            queryset = Branche.objects.filter(id__in=branch_ids)

        else:
            queryset = Branche.objects.none()

        # ADD COUNTS
        queryset = queryset.annotate(
            total_inscrit=Count('etudiant', filter=Q(etudiant__etat='inscrit')),
            total_suspendu=Count('etudiant', filter=Q(etudiant__etat='suspendu')),
            total_en_attente=Count('etudiant', filter=Q(etudiant__etat='en_attente')),
        )

        return queryset

    @action(detail=True, methods=['post'], url_path='upload-schedule')
    def upload_schedule(self, request, pk=None):
        branch = self.get_object()
        image = request.FILES.get('image')
        if not image:
            return Response({'detail': 'لم يتم إرسال أي صورة'}, status=400)
        if branch.schedule_image:
            branch.schedule_image.delete(save=False)
        branch.schedule_image = image
        branch.save(update_fields=['schedule_image'])
        serializer = self.get_serializer(branch)
        return Response(serializer.data, status=200)

    @action(detail=True, methods=['delete'], url_path='delete-schedule')
    def delete_schedule(self, request, pk=None):
        branch = self.get_object()
        if branch.schedule_image:
            branch.schedule_image.delete(save=False)
            branch.schedule_image = None
            branch.save(update_fields=['schedule_image'])
        return Response({'detail': 'تم حذف الجدول'}, status=200)

class ClasseViewSet(viewsets.ModelViewSet):
    queryset = Classe.objects.all()
    serializer_class = ClasseSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['branche']

    def get_queryset(self):
        user = self.request.user

        # admin général
        if user.role and user.role.title != 'teacher':
            queryset = Classe.objects.all()

        elif hasattr(user, 'classe') and user.classe:
            queryset = Classe.objects.filter(id=user.classe.id)

        else:
            queryset = Classe.objects.none()

        from django.db.models import Prefetch
        queryset = queryset.select_related('branche').prefetch_related(
            Prefetch('employees', queryset=Employee.objects.select_related('branche', 'job')))

        # ADD COUNTS
        queryset = queryset.annotate(
            total_inscrit=Count('etudiants', filter=Q(etudiants__etat='inscrit')),
            total_suspendu=Count('etudiants', filter=Q(etudiants__etat='suspendu')),
            total_en_attente=Count('etudiants', filter=Q(etudiants__etat='en_attente')),
        )

        return queryset

    def perform_update(self, serializer):
        old_branche_id = serializer.instance.branche_id
        instance = serializer.save()
        new_branche_id = instance.branche_id
        # If branch changed, move all students in this class to the new branch
        if old_branche_id and new_branche_id and old_branche_id != new_branche_id:
            instance.etudiants.all().update(branche_id=new_branche_id)

class ExamViewSet(viewsets.ModelViewSet):
    queryset = Exam.objects.all()
    serializer_class = ExamSerializer
    filter_backends = [DjangoFilterBackend]
    # filterset_fields = ['branche']

class EtudiantCertifiedViewSet(viewsets.ModelViewSet):
    queryset = EtudiantCertified.objects.all()
    serializer_class = EtudiantCertifiedSerializer
    filter_backends = [DjangoFilterBackend]

class AbsElmhdaraViewSet(viewsets.ModelViewSet):
    queryset = AbsElmhdara.objects.all()
    serializer_class = AbsElmhdaraSerializer
    filter_backends = [DjangoFilterBackend]
    
class NiveauViewSet(viewsets.ModelViewSet):
    queryset = Niveau.objects.annotate(student_count=Count('etudiant')).all()
    serializer_class = NiveauSerializer

class AgentViewSet(viewsets.ModelViewSet):
    queryset = Agent.objects.select_related('user_account')
    serializer_class = AgentSerializer

    def destroy(self, request, *args, **kwargs):
        agent = self.get_object()

        students = Etudiant.objects.filter(agent=agent)

        if students.exists():
            return Response(
                {
                    "message": "لا يمكن حذف الوكيل، مرتبط بطلاب",
                    "students": [
                        {
                            "id": s.id,
                            "student_name": s.student_name
                        } for s in students
                    ]
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        agent.delete()
        return Response(
            {"message": "تم حذف الوكيل بنجاح"},
            status=status.HTTP_204_NO_CONTENT
        )

    @action(detail=True, methods=['post'], url_path='reset-password')
    def reset_password(self, request, pk=None):
        agent = self.get_object()
        if not hasattr(agent, 'user_account') or agent.user_account is None:
            return Response({'detail': 'لا يوجد حساب لهذا الوكيل'}, status=400)
        user = agent.user_account
        user.set_password('1234')
        user.must_change_password = True
        user.save()
        return Response({'detail': 'تم إعادة تعيين كلمة المرور إلى 1234'}, status=200)

    @action(detail=True, methods=['post'], url_path='create-account')
    def create_account(self, request, pk=None):
        agent = self.get_object()

        # If agent already has a linked account, return it
        try:
            linked = agent.user_account
            return Response({'detail': 'الحساب موجود مسبقاً', 'phone': linked.phone}, status=200)
        except Exception:
            pass

        raw_phone = agent.phone or ''
        # Strip any leading + or spaces
        phone = raw_phone.strip().lstrip('+')
        # Strip Mauritanian country code prefix so login uses local 8-digit number
        for prefix in ('00222', '222'):
            if phone.startswith(prefix):
                phone = phone[len(prefix):]
                break
        phone = phone.strip()
        if not phone:
            return Response({'detail': 'لا يوجد رقم هاتف للوكيل'}, status=400)

        agent_role, _ = Job.objects.get_or_create(title='agent', defaults={'description': 'وكيل'})

        # Search by stripped phone OR by full stored phone (defensive)
        existing_user = Utilisateur.objects.filter(phone=phone).first()
        if not existing_user:
            existing_user = Utilisateur.objects.filter(phone=raw_phone.strip()).first()

        if existing_user:
            # User already exists — link agent profile and add agent role to extra_roles
            existing_user.agent_profile = agent
            if existing_user.role is None:
                existing_user.role = agent_role
            else:
                existing_user.extra_roles.add(agent_role)
            existing_user.save()
            return Response({'detail': 'تم ربط الحساب الموجود بالوكيل وإضافة دور الوكيل', 'phone': phone}, status=200)

        # No existing user — create a fresh account using the stripped (local) phone
        user = Utilisateur.objects.create_user(phone=phone, password=phone)
        user.first_name = agent.agent_name
        user.role = agent_role
        user.agent_profile = agent
        user.must_change_password = True
        user.save()
        return Response({'detail': 'تم إنشاء الحساب بنجاح', 'phone': phone, 'password': phone}, status=201)

    @action(detail=True, methods=['post'], url_path='mark-reminder')
    def mark_reminder(self, request, pk=None):
        agent = self.get_object()
        agent.last_reminder_sent = timezone.now()
        agent.save(update_fields=['last_reminder_sent'])
        return Response({'last_reminder_sent': agent.last_reminder_sent.isoformat()})

class AgentPaginationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AgentSerializer
    pagination_class = AgentPagination
    filter_backends = [DjangoFilterBackend]

    def get_queryset(self):
        qs = Agent.objects.all().order_by('-id')
        search = self.request.query_params.get('search', '').strip()
        if search:
            # Build variants: with and without 00222 prefix so user can search either way
            variants = {search}
            for prefix in ('00222', '222'):
                if search.startswith(prefix):
                    variants.add(search[len(prefix):])
                else:
                    variants.add(prefix + search)
            q = Q()
            for v in variants:
                q |= (
                    Q(agent_name__icontains=v) |
                    Q(phone__icontains=v) |
                    Q(phone_2__icontains=v) |
                    Q(whatsapp_phone__icontains=v) |
                    Q(profession__icontains=v)
                )
            qs = qs.filter(q)
        return qs

class AbsenceActivityViewSet(viewsets.ModelViewSet):
    queryset = AbsenceActivity.objects.all()
    serializer_class = AbsenceActivitySerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['activity', 'seance_number', 'student']

    @action(detail=False, methods=['post'], url_path='save-seance')
    def save_seance(self, request):
        """Set the absent students of one session of an activity.
        Body: {activity, seance_number, student_ids: [Etudiant ids]}. Students not in the list lose
        their absence for that session; only students registered in the activity are accepted."""
        try:
            activity = Activity.objects.get(pk=int(request.data.get('activity')))
            seance = int(request.data.get('seance_number'))
        except (TypeError, ValueError, Activity.DoesNotExist):
            return Response({'detail': 'النشاط أو رقم الحصة غير صالح.'}, status=400)
        if seance < 1:
            return Response({'detail': 'رقم الحصة غير صالح.'}, status=400)
        try:
            wanted = {int(i) for i in (request.data.get('student_ids') or [])}
        except (TypeError, ValueError):
            return Response({'detail': 'قائمة الطلاب غير صالحة.'}, status=400)

        active = set(Inscription.objects.filter(activity=activity, dismissed_at__isnull=True)
                     .values_list('student_id', flat=True))
        registered = wanted & active
        unknown = wanted - registered
        if unknown:
            return Response({'detail': 'بعض الطلاب غير مسجلين في هذا النشاط.', 'students': sorted(unknown)}, status=400)

        with db_transaction.atomic():
            current = AbsenceActivity.objects.filter(activity=activity, seance_number=seance)
            # only students still in the activity: a dismissed student's history is kept
            removed = current.filter(student_id__in=active).exclude(student_id__in=wanted).delete()[0]
            have = set(current.values_list('student_id', flat=True))
            AbsenceActivity.objects.bulk_create([
                AbsenceActivity(activity=activity, student_id=sid, seance_number=seance)
                for sid in wanted - have])
        rows = AbsenceActivity.objects.filter(activity=activity, seance_number=seance)
        return Response({
            'added': len(wanted - have), 'removed': removed,
            'absences': AbsenceActivitySerializer(rows, many=True).data,
        })

def _phone_search_variants(term: str):
    """Return a set of term variants with/without 00222 / 222 prefix."""
    variants = {term}
    for prefix in ('00222', '222'):
        if term.startswith(prefix):
            variants.add(term[len(prefix):])
        else:
            variants.add(prefix + term)
    return variants


def with_etudiant_relations(qs, prefix=''):
    """Load everything EtudiantSerializer shows in a few queries instead of ~10 per student."""
    from django.db.models import OuterRef, Prefetch, Subquery
    p = prefix
    qs = qs.select_related(
        f'{p}level', f'{p}classe', f'{p}classe__branche', f'{p}branche',
        f'{p}agent', f'{p}agent__user_account',
    ).prefetch_related(
        Prefetch(f'{p}classe__employees', queryset=Employee.objects.select_related('branche', 'job')),
    )
    last = (MonthlyReport.objects
            .filter(student=OuterRef(f'{p}pk' if not p else f'{p}id'), ahzab__isnull=False)
            .exclude(ahzab='').order_by('-created_at').values('ahzab')[:1])
    if not p:
        qs = qs.annotate(_last_ahzab=Subquery(last))
    return qs


class EtudiantViewSet(viewsets.ModelViewSet):
    queryset = Etudiant.objects.all()
    serializer_class = EtudiantSerializer
    pagination_class = EtudiantPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['agent_id', 'payment_nature', 'branche_id', 'etat']

    def get_queryset(self):
        from django.db.models import Subquery, OuterRef
        from datetime import date as date_type

        queryset = with_etudiant_relations(Etudiant.objects.all())
        inscrire_param = self.request.query_params.get('inscrire', None)

        if inscrire_param == 'all':
            pass
        elif inscrire_param is None or inscrire_param == '1':
            queryset = queryset.filter(is_inscrire=1)
        elif inscrire_param == '0':
            queryset = queryset.filter(is_inscrire=0)

        user = self.request.user
        if user.role and user.role.title == 'admin_m':
            queryset = queryset.filter(branche__in=user.branches.all())

        level_id_param = self.request.query_params.get('level_id', None)
        if level_id_param:
            queryset = queryset.filter(level_id=level_id_param)

        if self.request.query_params.get('date_today') == '1':
            from django.utils import timezone
            queryset = queryset.filter(date_count=timezone.localdate())

        classe_param = self.request.query_params.get('classe', None) or self.request.query_params.get('classe_id', None)
        as_of_param  = self.request.query_params.get('as_of', None)

        if classe_param:
            if as_of_param:
                try:
                    from django.db.models import Q as DQ
                    as_of_date = date_type.fromisoformat(as_of_param)
                    latest_class = StudentClassHistory.objects.filter(
                        student=OuterRef('pk'),
                        from_date__lte=as_of_date
                    ).order_by('-from_date').values('classe_id')[:1]

                    queryset = queryset.annotate(
                        class_as_of=Subquery(latest_class)
                    ).filter(
                        # Has history → history points to this class
                        DQ(class_as_of=int(classe_param)) |
                        # No history yet (existing student before tracking) → use current class
                        DQ(class_as_of__isnull=True, classe_id=int(classe_param))
                    )
                except (ValueError, TypeError):
                    queryset = queryset.filter(classe_id=int(classe_param))
            else:
                queryset = queryset.filter(classe_id=int(classe_param))

        search = self.request.query_params.get('search', '').strip()
        if search:
            q = Q()
            for v in _phone_search_variants(search):
                q |= (
                    Q(student_name__icontains=v) |
                    Q(phone__icontains=v) |
                    Q(nni__icontains=v) |
                    Q(agent__agent_name__icontains=v) |
                    Q(agent__phone__icontains=v) |
                    Q(agent__phone_2__icontains=v) |
                    Q(agent__whatsapp_phone__icontains=v) |
                    Q(classe__nom__icontains=v) |
                    Q(branche__nom__icontains=v)
                )
            queryset = queryset.filter(q)
            # Prioritise names that START WITH the term over those that only contain it
            from django.db.models import Case, When, IntegerField as _Int
            queryset = queryset.annotate(
                _name_prio=Case(
                    When(student_name__istartswith=search, then=0),
                    default=1,
                    output_field=_Int(),
                )
            ).order_by('_name_prio', '-id')
            return queryset

        ordering = self.request.query_params.get('ordering', None)
        if ordering == 'id':
            return queryset.order_by('id')
        return queryset.order_by('-id')

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        instance = serializer.save()

        # Log initial class/branch assignment
        if instance.classe_id or instance.branche_id:
            from django.utils import timezone
            StudentClassHistory.objects.create(
                student=instance,
                classe_id=instance.classe_id,
                branche_id=instance.branche_id,
                from_date=instance.date_count or timezone.localdate(),
            )

        response_serializer = self.get_serializer(instance)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        from django.utils import timezone
        instance = serializer.instance
        old_level_id = instance.level_id
        old_fee = Decimal(str(instance.remaining))
        old_classe_id = instance.classe_id
        old_branche_id = instance.branche_id
        old_payment_nature = instance.payment_nature
        old_discount = instance.discount

        updated = serializer.save()

        # Log new class/branch if it changed (transfer event)
        if updated.classe_id != old_classe_id or updated.branche_id != old_branche_id:
            StudentClassHistory.objects.create(
                student=updated,
                classe_id=updated.classe_id,
                branche_id=updated.branche_id,
                from_date=timezone.localdate(),
            )

        if updated.level_id != old_level_id and old_fee > 0:
            self._freeze_past_months_at_old_fee(updated, old_fee)

        # Months the user chose (in the up-fee confirm dialog) to receive the NEW fee;
        # every other past unpaid month stays frozen at the old fee.
        apply_new = self.request.data.get('apply_new_fee_months') or []

        # When switching to free, freeze past months at the old fee so they remain owed
        if updated.payment_nature == 'free' and old_payment_nature != 'free' and old_fee > 0:
            self._freeze_past_months_at_old_fee(updated, old_fee, apply_new)

        # When discount changes, freeze past months at the old net fee
        elif updated.discount != old_discount and old_fee > 0:
            self._freeze_past_months_at_old_fee(updated, old_fee, apply_new)

        return updated

    def _freeze_past_months_at_old_fee(self, student, old_fee, apply_new=None):
        """Past unpaid months keep the old fee (a Paiement row is created at the old amount).
        Months listed in apply_new ([{academic_year: '2026-2027', month: 11}, ...]) take the
        student's NEW fee instead: no frozen row, and an existing unpaid/partial row is re-priced."""
        import datetime as dt_mod
        today = timezone.localdate()
        inscription_date = student.date_inscription
        if not inscription_date:
            return

        apply_keys = set()
        for item in (apply_new or []):
            try:
                apply_keys.add((str(item.get('academic_year')), int(item.get('month'))))
            except (AttributeError, TypeError, ValueError):
                continue
        new_fee = Decimal('0') if student.payment_nature == 'free' else Decimal(str(student.remaining or 0))

        def due_for(fee, cal_year, month):
            if cal_year == inscription_date.year and month == inscription_date.month:
                days_in_month = monthrange(cal_year, month)[1]
                proportion = _inscription_month_proportion(inscription_date.day, days_in_month)
                return (fee * proportion).quantize(Decimal("0.01"))
            return fee

        insc_month_start = dt_mod.date(inscription_date.year, inscription_date.month, 1)
        cur_month_start  = dt_mod.date(today.year, today.month, 1)

        # Process ALL academic years that started before today
        for ay in AcademicYear.objects.filter(start_date__lte=today).order_by('start_date'):
            ay_start = ay.start_date
            sm = ay_start.month  # academic year start month (e.g. 10)
            months_in_order = list(range(sm, 13)) + list(range(1, sm))

            for month in months_in_order:
                cal_year = ay_start.year if month >= sm else ay_start.year + 1
                month_date = dt_mod.date(cal_year, month, 1)

                if month_date < insc_month_start:
                    continue  # before inscription — skip

                if month_date >= cur_month_start:
                    break  # current or future month — stop

                existing = Paiement.objects.filter(
                    etudiant=student,
                    academic_year=ay,
                    month=month
                ).first()

                if (str(ay.year), month) in apply_keys:
                    # new fee for this month: re-price an unpaid/partial row, else leave it to the live fee
                    if existing and existing.remaining_amount > 0:
                        new_due = due_for(new_fee, cal_year, month)
                        existing.due_amount = new_due
                        existing.remaining_amount = max(new_due - existing.paid_amount, Decimal('0.00'))
                        existing.save(update_fields=['due_amount', 'remaining_amount'])
                    continue

                if not existing:
                    due = due_for(old_fee, cal_year, month)
                    Paiement.objects.create(
                        etudiant=student,
                        academic_year=ay,
                        month=month,
                        due_amount=due,
                        paid_amount=Decimal('0.00'),
                        remaining_amount=due,
                        user=None,
                    )

    def destroy(self, request, *args, **kwargs):
        student = self.get_object()
        has_reports      = MonthlyReport.objects.filter(student=student).exists()
        has_transactions = Transaction.objects.filter(student=student).exists()
        if has_reports or has_transactions:
            reasons = []
            if has_reports:      reasons.append('تقارير شهرية')
            if has_transactions: reasons.append('معاملات مالية')
            return Response(
                {'error': f'لا يمكن حذف الطالب لوجود {" و".join(reasons)} مرتبطة به'},
                status=status.HTTP_400_BAD_REQUEST
            )
        return super().destroy(request, *args, **kwargs)

    @action(detail=False, methods=['get'], url_path='etudiants-search-custem')
    def etudiants_search_custom(self, request):

        search = request.query_params.get('search', '').strip()
        page = int(request.query_params.get('page', 1))
        page_size = int(request.query_params.get('page_size', 10))

        queryset = (
            Etudiant.objects
            .select_related('agent', 'classe', 'branche')  # مهم للأداء
        )

        user = request.user

        if (
            user.role 
            and user.role.title == 'teacher' 
            and user.classe
        ):
            queryset = queryset.filter(
                classe=user.classe
            ).distinct()

        # =========================
        # 🔍 SMART SEARCH
        # =========================
        if search:
            terms = search.split()

            query = Q()
            for term in terms:
                term_q = Q()
                for v in _phone_search_variants(term):
                    term_q |= (
                        Q(student_name__icontains=v) |
                        Q(phone__icontains=v) |
                        Q(agent__agent_name__icontains=v) |
                        Q(agent__phone__icontains=v) |
                        Q(agent__phone_2__icontains=v) |
                        Q(agent__whatsapp_phone__icontains=v)
                    )
                query &= term_q

            queryset = queryset.filter(query)

        # =========================
        # ORDERING
        # =========================
        queryset = queryset.order_by('student_name')

        # =========================
        # PAGINATION
        # =========================
        total = queryset.count()
        start = (page - 1) * page_size
        end = start + page_size

        results = queryset[start:end]

        # =========================
        # 🔥 CUSTOM RESPONSE (NO HEAVY SERIALIZER)
        # =========================
        data = [
            {
                "id": e.id,
                "student_name": e.student_name,
                "phone": e.phone,
                "classe_name": e.classe.nom if e.classe else None,
                "classe": {
                    "id": e.classe.id,
                    "nom": e.classe.nom,
                    "employees": [
                        {
                            "id": emp.id,
                            "full_name": emp.full_name
                        }
                        for emp in e.classe.employees.all()
                    ]
                } if e.classe else None,
                "branche_name": e.branche.nom if e.branche else None,
            }
            for e in results
        ]

        return Response({
            "count": total,
            "page": page,
            "page_size": page_size,
            "results": data
        }, status=status.HTTP_200_OK)

class MoisViewSet(viewsets.ModelViewSet):
    queryset = Mois.objects.all()
    serializer_class = MoisSerializer

class AccountCategoryViewSet(viewsets.ModelViewSet):
    queryset = AccountCategory.objects.all()
    serializer_class = AccountCategorySerializer

    def destroy(self, request, *args, **kwargs):
        category = self.get_object()
        n = category.accounts.count()
        nb = category.banks.count()
        if n or nb:
            parts = ([f'{n} حساب'] if n else []) + ([f'{nb} بنك'] if nb else [])
            return Response(
                {'detail': f'لا يمكن حذف الفئة «{category.name}» لأنها مرتبطة بـ {" و".join(parts)}. انقلها إلى فئة أخرى أولاً.'},
                status=status.HTTP_400_BAD_REQUEST)
        return super().destroy(request, *args, **kwargs)

class InscriptionViewSet(viewsets.ModelViewSet):
    queryset = with_etudiant_relations(Inscription.objects.select_related('activity'), 'student__')
    serializer_class = InscriptionSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['activity', 'student']

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action == 'list' and self.request.GET.get('include_dismissed') != '1':
            qs = qs.filter(dismissed_at__isnull=True)
        return qs

    def create(self, request, *args, **kwargs):
        # A student dismissed earlier and registered again: reactivate the same row
        old = Inscription.objects.filter(
            student_id=request.data.get('student_id'), activity_id=request.data.get('activity_id'),
            dismissed_at__isnull=False).first()
        if old:
            old.dismissed_at = None
            old.montant = Decimal(str(request.data.get('montant') or old.montant))
            if request.data.get('date_inscription'):
                old.date_inscription = request.data['date_inscription']
            old.save(update_fields=['dismissed_at', 'montant', 'date_inscription'])
            return Response(self.get_serializer(old).data, status=status.HTTP_201_CREATED)
        return super().create(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        inscription = self.get_object()
        if inscription.montant_pay > 0 or inscription.transactions.exists():
            return Response(
                {'detail': 'لا يمكن فصل الطالب من هذا النشاط لأنه دفع مبلغا مقابله.'},
                status=status.HTTP_400_BAD_REQUEST)
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=['post'])
    def dismiss(self, request, pk=None):
        """فصل: remove a student from an activity, optionally refunding all or part of what was paid.
        Unpaid registration -> deleted. Paid -> refund recorded as a 'minus' transaction on the chosen
        cash box / bank, and the registration is kept as dismissed (due = what is finally kept)."""
        with db_transaction.atomic():
            insc = Inscription.objects.select_for_update().select_related('student', 'activity').get(pk=pk)
            if insc.dismissed_at:
                return Response({'detail': 'هذا الطالب مفصول من النشاط مسبقا.'}, status=400)
            paid = insc.montant_pay or Decimal('0')
            if paid <= 0 and not insc.transactions.exists():
                insc.delete()
                return Response({'deleted': True, 'refund': 0})

            try:
                refund = Decimal(str(request.data.get('refund_amount') or 0)).quantize(Decimal('0.01'))
            except Exception:
                return Response({'detail': 'مبلغ الاسترجاع غير صالح.'}, status=400)
            if refund < 0 or refund > paid:
                return Response({'detail': f'مبلغ الاسترجاع يجب أن يكون بين 0 و {paid}.'}, status=400)

            receipt_id = None
            if refund > 0:
                bank = BankAccount.objects.filter(pk=request.data.get('bank_id')).first()
                if not bank:
                    return Response({'detail': 'يرجى اختيار الصندوق أو البنك الذي يخرج منه المبلغ.'}, status=400)
                if bank.balance < refund:
                    return Response({'detail': f'رصيد «{bank.bank_name}» ({bank.balance}) لا يكفي لاسترجاع {refund}.'}, status=400)
                tx = Transaction.objects.create(
                    student=insc.student, inscription=insc, bank=bank, type='minus',
                    paid_amount=refund, user=request.user,
                    description=f'استرجاع رسوم نشاط أو دورة تكوينية {{ {insc.activity.name} }} بعد فصل التلميذ(ة) : {insc.student.student_name}',
                )  # the post_save signal lowers the bank balance and montant_pay
                receipt = Receipt.objects.create(
                    student=insc.student, total_amount=refund, receipt_date=timezone.now().date(),
                    created_by=request.user, receipt_description=tx.description)
                ReceiptPayment.objects.create(receipt=receipt, transaction=tx)
                receipt_id = receipt.pk

            insc.refresh_from_db()
            insc.montant = insc.montant_pay  # nothing left to pay after dismissal
            insc.dismissed_at = timezone.now().date()
            insc.save(update_fields=['montant', 'dismissed_at'])
            return Response({'deleted': False, 'refund': refund, 'kept': insc.montant_pay, 'receipt_id': receipt_id})

class GarantViewSet(viewsets.ModelViewSet):
    queryset = Garant.objects.all()
    serializer_class = GarantSerializer
    # filter_backends = [DjangoFilterBackend]
    # filterset_fields = ['activity', 'student']

class JobViewSet(viewsets.ModelViewSet):
    queryset = Job.objects.all()
    serializer_class = JobSerializer

class AccountViewSet(viewsets.ModelViewSet):
    queryset = Account.objects.all()
    serializer_class = AccountSerializer

    def destroy(self, request, *args, **kwargs):
        account = self.get_object()
        links = [
            (account.transactions.count(), 'عملية مالية'),
            (account.receipts.count(), 'وصل'),
            (Garant.objects.filter(account=account).count(), 'كفيل'),
        ]
        used = [f'{n} {label}' for n, label in links if n]
        if used:
            return Response(
                {'detail': f'لا يمكن حذف الحساب «{account.name}» لأنه مرتبط بـ ' + ' و '.join(used) + '.'},
                status=status.HTTP_400_BAD_REQUEST)
        return super().destroy(request, *args, **kwargs)

    def create(self, request, *args, **kwargs):
        from rest_framework import status as drf_status
        opening_balance = request.data.get('opening_balance')
        opening_type = request.data.get('opening_balance_type', 'plus')

        data = {k: v for k, v in request.data.items()
                if k not in ('opening_balance', 'opening_balance_type')}
        if not data.get('balance'):
            data['balance'] = 0

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        account = serializer.save()

        if opening_balance:
            try:
                amount = Decimal(str(opening_balance))
                if amount > 0:
                    Transaction.objects.create(
                        account=account,
                        paid_amount=amount,
                        type=opening_type,
                        description='الرصيد الافتتاحي',
                        user=request.user,
                        is_opening=True,
                    )
            except Exception:
                pass

        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=drf_status.HTTP_201_CREATED, headers=headers)

    @action(detail=False, methods=['get'], url_path='next-number')
    def next_number(self, request):
        """GET ?category=<id>[&exclude=<account id>][&exclude_bank=<bank id>] → {"number": "1003"|null}"""
        cat = AccountCategory.objects.filter(pk=request.GET.get('category') or 0).first()
        if not cat:
            return Response({'number': None})
        return Response({'number': cat.next_account_number(exclude_id=request.GET.get('exclude') or None,
                                                           exclude_bank_id=request.GET.get('exclude_bank') or None),
                         'start_number': cat.start_number})

    @action(detail=False, methods=['get'], url_path='totals')
    def totals(self, request):
        from django.db.models import Sum, Case, When, Value, DecimalField
        from django.db.models.functions import Coalesce

        date_from = request.query_params.get('date_from')
        date_to   = request.query_params.get('date_to')

        def apply_dates(qs):
            if date_from:
                qs = qs.filter(date__date__gte=date_from)
            if date_to:
                qs = qs.filter(date__date__lte=date_to)
            return qs

        def compute(qs):
            qs = apply_dates(qs)
            stats = qs.aggregate(
                total_plus=Coalesce(
                    Sum(Case(When(type='plus', then='paid_amount'), default=Value(0), output_field=DecimalField())),
                    Value(0), output_field=DecimalField()
                ),
                total_minus=Coalesce(
                    Sum(Case(When(type='minus', then='paid_amount'), default=Value(0), output_field=DecimalField())),
                    Value(0), output_field=DecimalField()
                ),
            )
            stats['balance'] = stats['total_plus'] - stats['total_minus']
            return stats

        return Response({
            'accounts': compute(Transaction.objects.filter(account__isnull=False)),
            'banks':    compute(Transaction.objects.filter(bank__isnull=False)),
        })

    @action(detail=False, methods=['get'], url_path='per-totals')
    def per_totals(self, request):
        from django.db.models import Sum, Case, When, Value, DecimalField
        from django.db.models.functions import Coalesce

        date_from = request.query_params.get('date_from')
        date_to   = request.query_params.get('date_to')

        def apply_dates(qs):
            if date_from:
                qs = qs.filter(date__date__gte=date_from)
            if date_to:
                qs = qs.filter(date__date__lte=date_to)
            return qs

        def group(qs, group_field):
            qs = apply_dates(qs)
            rows = qs.values(group_field).annotate(
                total_plus=Coalesce(
                    Sum(Case(When(type='plus', then='paid_amount'), default=Value(0), output_field=DecimalField())),
                    Value(0), output_field=DecimalField()
                ),
                total_minus=Coalesce(
                    Sum(Case(When(type='minus', then='paid_amount'), default=Value(0), output_field=DecimalField())),
                    Value(0), output_field=DecimalField()
                ),
            )
            result = {}
            for row in rows:
                row['balance'] = row['total_plus'] - row['total_minus']
                result[str(row[group_field])] = {
                    'total_plus': float(row['total_plus']),
                    'total_minus': float(row['total_minus']),
                    'balance': float(row['balance']),
                }
            return result

        return Response({
            'accounts': group(Transaction.objects.filter(account__isnull=False), 'account_id'),
            'banks':    group(Transaction.objects.filter(bank__isnull=False), 'bank_id'),
        })

class TransactionViewSet(viewsets.ModelViewSet):
    queryset = Transaction.objects.all()
    serializer_class = TransactionSerializer

    def perform_create(self, serializer):
        transaction = serializer.save(user=self.request.user)

        # إنشاء إيصال مرتبط بالعملية
        receipt = Receipt.objects.create(
            student=transaction.student,
            agent=transaction.agent,
            account=transaction.account,
            employee=transaction.employee,
            total_amount=transaction.paid_amount,
            receipt_date=timezone.now().date(),
            created_by=self.request.user,
            receipt_description=transaction.description
        )

        ReceiptPayment.objects.create(
            receipt=receipt,
            transaction=transaction
        )
        return transaction, receipt

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        transaction, receipt = self.perform_create(serializer)

        return Response({
            "message": "Paiement traité avec succès",
            "receipt_id": receipt.pk,
            # "receipt_date": receipt.receipt_date.strftime("%Y-%m-%d | %H:%M"),
            "receipt_date": transaction.date.strftime("%Y-%m-%d | %H:%M"),
            "created_by": transaction.user.first_name if transaction.user else None,
            "transaction": serializer.data
        }, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        with db_transaction.atomic():
            old_instance = self.get_object()
            old_amount = Decimal(str(old_instance.paid_amount))
            old_type = old_instance.type
            old_bank = old_instance.bank
            old_account = old_instance.account
            transfer_ref = old_instance.transfer_ref

            # Save without triggering the balance signal
            updated_tx = serializer.save(is_adjustment=True)

            def adjust(obj, field, amount, op):
                if not obj:
                    return
                current = Decimal(str(getattr(obj, field, 0)))
                setattr(obj, field, current + amount if op == 'plus' else current - amount)
                obj.save(update_fields=[field])

            # Reverse old effect on this transaction
            reverse = 'minus' if old_type == 'plus' else 'plus'
            adjust(old_bank, 'balance', old_amount, reverse)
            adjust(old_account, 'balance', old_amount, reverse)

            # Apply new effect on this transaction
            new_amount = Decimal(str(updated_tx.paid_amount))
            adjust(updated_tx.bank, 'balance', new_amount, updated_tx.type)
            adjust(updated_tx.account, 'balance', new_amount, updated_tx.type)

            # If this is a bank transfer, sync the partner transaction
            if transfer_ref:
                partner = Transaction.objects.filter(
                    transfer_ref=transfer_ref
                ).exclude(id=updated_tx.id).first()
                if partner:
                    partner_old_amount = Decimal(str(partner.paid_amount))
                    partner_old_type = partner.type
                    partner_bank = partner.bank
                    partner_account = partner.account   # bank → account transfer
                    # Reverse old partner balance
                    partner_reverse = 'minus' if partner_old_type == 'plus' else 'plus'
                    adjust(partner_bank, 'balance', partner_old_amount, partner_reverse)
                    adjust(partner_account, 'balance', partner_old_amount, partner_reverse)
                    # Update partner amount and apply new balance
                    partner.paid_amount = new_amount
                    partner._skip_signal = True
                    partner.save(update_fields=['paid_amount'])
                    adjust(partner_bank, 'balance', new_amount, partner_old_type)
                    adjust(partner_account, 'balance', new_amount, partner_old_type)

            return updated_tx

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()

        serializer = self.get_serializer(
            instance, data=request.data, partial=partial
        )
        serializer.is_valid(raise_exception=True)

        transaction = self.perform_update(serializer)

        return Response(
            {
                "message": "تم تعديل المعاملة بنجاح ",
                "transaction": TransactionSerializer(transaction).data,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=['get'], url_path='bank-statistics')
    def bank_statistics(self, request):

        account_id = request.GET.get('account_id')
        date_from  = request.GET.get('date_from')   # YYYY-MM-DD
        date_to    = request.GET.get('date_to')     # YYYY-MM-DD

        qs = Transaction.objects.filter(account_id=account_id)
        if date_from:
            qs = qs.filter(date__gte=date_from)
        if date_to:
            qs = qs.filter(date__lte=date_to)

        stats = (
            qs.values(
                bank_name=Case(
                    When(bank__category=1, then=Value('الصندوق')),
                    default=F('bank__bank_name'),
                    output_field=CharField()
                )
            )
            .annotate(
                total_plus=Coalesce(
                    Sum(
                        Case(
                            When(type='plus', then=F('paid_amount')),
                            default=Value(0),
                            output_field=DecimalField()
                        )
                    ),
                    Value(0),
                    output_field=DecimalField()
                ),
                total_minus=Coalesce(
                    Sum(
                        Case(
                            When(type='minus', then=F('paid_amount')),
                            default=Value(0),
                            output_field=DecimalField()
                        )
                    ),
                    Value(0),
                    output_field=DecimalField()
                )
            )
        )

        result = []
        total_plus = 0
        total_minus = 0

        for row in stats:
            balance = row["total_plus"] - row["total_minus"]

            result.append({
                "bank_name": row["bank_name"],
                "total_plus": row["total_plus"],
                "total_minus": row["total_minus"],
                "balance": balance
            })

            total_plus += row["total_plus"]
            total_minus += row["total_minus"]

        totals = {
            "total_plus": total_plus,
            "total_minus": total_minus,
            "balance": total_plus - total_minus
        }

        return Response({
            "banks": result,
            "totals": totals
        })

class PaiementViewSet(viewsets.ModelViewSet):
    queryset = with_etudiant_relations(
        Paiement.objects.select_related('agent', 'agent__user_account', 'academic_year'), 'etudiant__')
    serializer_class = PaiementSerializer
    permission_classes = [IsAuthenticated] 
    filterset_fields = ['agent', 'etudiant']

    @action(detail=False, methods=['post'])
    def process_payment(self, request):
        """
        Process payment: use single-student logic if no agent, multi-student logic if agent exists.
        """
        data = request.data
        agent_id = data.get("agent")
        payments = data.get("payments", [])  # list of {student, month, due_amount, paid_amount}
        extras = data.get("extras", [])  # list of {student, month, due_amount, paid_amount}
        bank_id = data.get("bank")
        agent_name = data.get("agent_name")


        if not payments and not extras:
            return Response({"error": "No payments provided"}, status=400)

        with transaction.atomic():

            if not agent_id:
                created_transactions = []

                student_id = data.get("student")
                if not student_id:
                    return Response({"error": "No student provided"}, status=400)

                student = Etudiant.objects.get(pk=student_id)

                # The server splits the amount between the months itself, using each month's
                # real balance (prorated registration month, discounts, earlier partial payments),
                # so a stale client can't record a full fee on a prorated / partly paid month.
                payments = split_payment_by_month_balance(student, payments)

                # 🔹 Totaux
                total_due = sum(Decimal(str(p["due_amount"])) for p in payments)
                total_paid_months = sum(Decimal(str(p["paid_amount"])) for p in payments)
                total_extras = sum(Decimal(str(e["amount"])) for e in extras)
                total_paid = total_paid_months + total_extras
                total_remaining = max(Decimal("0.0"), total_due - total_paid_months)

                months_str = ", ".join(str(p["month"]) for p in payments)
                months_ar = ", ".join(p["month_name_ar"] for p in payments)

                description = f"الطالب(ة) {student.student_name} سدد(ت) الأشهر: {{ {months_ar} }}"
                if extras:
                    description += " + " + ", ".join(e["des"] for e in extras)

                # 🧾 Receipt
                receipt = Receipt.objects.create(
                    student=student,
                    agent_id=None,
                    total_amount=total_paid,
                    receipt_date=timezone.now(),
                    created_by=request.user,
                    receipt_description=description
                )

                # 💳 Transaction principale (mois)
                if payments:
                    txn = Transaction.objects.create(
                        student=student,
                        agent_id=None,
                        month=months_str,
                        due_amount=total_due,
                        paid_amount=total_paid_months,
                        remaining_amount=total_remaining,
                        date=timezone.now(),
                        description=description,
                        bank_id=bank_id,
                        user=request.user
                    )
                    ReceiptPayment.objects.create(receipt=receipt, transaction=txn)
                    created_transactions.append(txn.pk)

                # ➕ Extras (transactions séparées)
                for ex in extras:
                    txn = Transaction.objects.create(
                        student=student,
                        agent_id=None,
                        month=None,
                        due_amount=0,
                        paid_amount=Decimal(str(ex["amount"])),
                        remaining_amount=0,
                        date=timezone.now(),
                        description=f"الطالب(ة) {student.student_name} سدد(ت): {{ {ex['des']} }}",
                        bank_id=bank_id,
                        user=request.user
                    )
                    PaiementTransations.objects.create(
                        receipt=receipt,
                        etudiant=student,
                        academic_year_id=ex["academic_year"],
                        month=None,
                        due_amount=0,
                        paid_amount=Decimal(str(ex["amount"])),
                        description=ex["des"],
                        remaining_amount= 0,
                        bank_id=bank_id,
                        agent_id=None,
                        user=request.user
                    )
                    ReceiptPayment.objects.create(receipt=receipt, transaction=txn)
                    created_transactions.append(txn.pk)

                # 📊 Paiement (cumulatif par mois)
                for p in payments:
                    paiement, created = Paiement.objects.get_or_create(
                        etudiant=student,
                        academic_year_id=p["academic_year"],
                        month=p["month"],
                        defaults={
                            "due_amount": Decimal(str(p["due_amount"])),
                            "paid_amount": Decimal(str(p["paid_amount"])),
                            "remaining_amount": max(
                                Decimal("0.0"),
                                Decimal(str(p["due_amount"])) - Decimal(str(p["paid_amount"]))
                            ),
                            "bank_id": bank_id,
                            "agent_id": None,
                            "user": request.user
                        }
                    )
                    PaiementTransations.objects.create(
                        receipt=receipt,
                        etudiant=student,
                        academic_year_id=p["academic_year"],
                        month=p["month"],
                        due_amount=Decimal(str(p["due_amount"])),
                        paid_amount=Decimal(str(p["paid_amount"])),
                        remaining_amount= max(
                            Decimal("0.0"),
                            Decimal(str(p["due_amount"])) - Decimal(str(p["paid_amount"]))
                        ),
                        bank_id=bank_id,
                        agent_id=None,
                        user=request.user
                    )

                    if not created:
                        paiement.paid_amount += Decimal(str(p["paid_amount"]))
                        paiement.remaining_amount = max(
                            Decimal("0.0"),
                            paiement.due_amount - paiement.paid_amount
                        )
                        paiement.bank_id = bank_id
                        paiement.user = request.user
                        paiement.save()

            else:
                # ================================
                # 🔹 Paiement avec agent
                # ================================

                created_transactions = []

                # 🔹 Totaux
                total_due = sum(Decimal(str(p["due_amount"])) for p in payments)
                total_paid_months = sum(Decimal(str(p["paid_amount"])) for p in payments)
                total_extras = sum(Decimal(str(e["amount"])) for e in extras)
                total_paid = total_paid_months + total_extras
                total_remaining = max(Decimal("0.0"), total_due - total_paid_months)

                # 🔹 Mois combinés
                months_str = ", ".join(str(p["month"]) for p in payments)
                months_ar = ", ".join(p["month_name_ar"] for p in payments)

                # 🔹 Description
                description = f"الوكيل(ة) {agent_name} سدد(ت) الأشهر: {{ {months_ar} }}"
                if extras:
                    description += " + " + ", ".join(e["des"] for e in extras)

                # ================================
                # 🧾 Receipt
                # ================================
                receipt = Receipt.objects.create(
                    student=None,
                    agent_id=agent_id,
                    total_amount=total_paid,
                    receipt_date=timezone.now(),
                    created_by=request.user,
                    receipt_description=description
                )

                # ================================
                # 💳 Transaction principale (mois groupés)
                # ================================
                if payments:
                    txn = Transaction.objects.create(
                        student=None,
                        agent_id=agent_id,
                        month=months_str,
                        due_amount=total_due,
                        paid_amount=total_paid_months,
                        remaining_amount=total_remaining,
                        date=timezone.now(),
                        description=description,
                        bank_id=bank_id,
                        user=request.user
                    )
                    ReceiptPayment.objects.create(receipt=receipt, transaction=txn)
                    created_transactions.append(txn.pk)

                # ================================
                # ➕ Transactions extras
                # ================================
                for ex in extras:
                    txn = Transaction.objects.create(
                        student=None,
                        agent_id=agent_id,
                        month=None,
                        due_amount=0,
                        paid_amount=Decimal(str(ex["amount"])),
                        remaining_amount=0,
                        date=timezone.now(),
                        description=f"الوكيل(ة) {agent_name} سدد(ت): {{ {ex['des']} }}",
                        bank_id=bank_id,
                        user=request.user
                    )
                    PaiementTransations.objects.create(
                        receipt=receipt,
                        etudiant=None,
                        academic_year_id=ex["academic_year"],
                        month=None,
                        due_amount=0,
                        paid_amount=Decimal(str(ex["amount"])),
                        description=ex["des"],
                        remaining_amount= 0,
                        bank_id=bank_id,
                        agent_id=agent_id,
                        user=request.user
                    )
                    ReceiptPayment.objects.create(receipt=receipt, transaction=txn)
                    created_transactions.append(txn.pk)

                # ================================
                # 📊 Paiement (cumulatif par étudiant / mois)
                # ================================
                for p in payments:
                    student = Etudiant.objects.get(pk=p["student"])

                    paiement, created = Paiement.objects.get_or_create(
                        etudiant=student,
                        academic_year_id=p["academic_year"],
                        month=p["month"],
                        defaults={
                            "due_amount": Decimal(str(p["due_amount"])),
                            "paid_amount": Decimal(str(p["paid_amount"])),
                            "remaining_amount": max(
                                Decimal("0.0"),
                                Decimal(str(p["due_amount"])) - Decimal(str(p["paid_amount"]))
                            ),
                            "bank_id": bank_id,
                            "agent_id": agent_id,
                            "user": request.user
                        }
                    )
                    PaiementTransations.objects.create(
                        receipt=receipt,
                        etudiant=student,
                        academic_year_id=p["academic_year"],
                        month=p["month"],
                        due_amount=Decimal(str(p["due_amount"])),
                        paid_amount=Decimal(str(p["paid_amount"])),
                        remaining_amount= max(
                            Decimal("0.0"),
                            Decimal(str(p["due_amount"])) - Decimal(str(p["paid_amount"]))
                        ),
                        bank_id=bank_id,
                        agent_id=agent_id,
                        user=request.user
                    )

                    if not created:
                        paiement.paid_amount += Decimal(str(p["paid_amount"]))
                        paiement.remaining_amount = max(
                            Decimal("0.0"),
                            paiement.due_amount - paiement.paid_amount
                        )
                        paiement.bank_id = bank_id
                        paiement.agent_id = agent_id
                        paiement.user = request.user
                        paiement.save()

        return Response({
            "message": "Paiement traité avec succès",
            "receipt_id": receipt.pk,
            "receipt_date": receipt.receipt_date.strftime("%Y-%m-%d | %H:%M:%S"),
            "transactions": created_transactions,
            "created_by": request.user.first_name,
        })

    def perform_update(self, serializer):
        with db_transaction.atomic():

            paiement = self.get_object()

            old_paid = paiement.paid_amount
            new_paid = Decimal(self.request.data.get("paid_amount"))
            new_bank = self.request.data.get("bank_id")
            delta = new_paid - old_paid
            remaining_amount =  paiement.due_amount - new_paid



            # 1️⃣ Update paiement
            paiement.paid_amount = new_paid
            paiement.bank_id = new_bank
            paiement.remaining_amount = remaining_amount
            paiement.save()

            # ⛔ No change → no transaction
            if delta == 0:
                return

            etudiant = paiement.etudiant
            student_name = etudiant.student_name if etudiant else ""
            # # 2️⃣ Update bank balance
            # bank.balance += delta
            # bank.save()

            month_number = paiement.month
            month_name = MONTHS_AR.get(month_number, "")

            # 3️⃣ Create adjustment transaction
            Transaction.objects.create(
                student=paiement.etudiant,
                agent=paiement.agent,
                month=str(paiement.month),
                due_amount=paiement.due_amount,
                paid_amount=abs(delta),
                remaining_amount=remaining_amount,
                description=f"تعديل دفع شهر {month_name}, {student_name}",
                type="plus" if delta > 0 else "minus",
                bank_id=new_bank,
                user=self.request.user,
                is_adjustment=False,
                related_transaction=None  # or original transaction if you store it
            )

    @action(detail=True, methods=['post'])
    def delete_payment(self, request, pk=None):
        """
        Supprime un paiement et ajuste le solde de la banque + enregistre la transaction d'annulation.
        """
        try:
            paiement = self.get_object()
            bank = paiement.bank

            with transaction.atomic():
                paid_amount = Decimal(str(paiement.paid_amount))
                student = paiement.etudiant

                # 🔹 Supprimer le paiement
                paiement.delete()

                # 🔹 Mettre à jour le solde de la banque (si le modèle contient 'balance')
                if bank and hasattr(bank, "balance"):
                    bank.balance = Decimal(bank.balance) - Decimal(paid_amount)
                    bank.save()
                # 🔹 Créer une description lisible en arabe
                month_name_ar = paiement.month_name if hasattr(paiement, "get_month_display") else ARABIC_MONTHS[int(paiement.month) - 1]
                description = f"تم حذف دفعة الطالب(ة) {student.student_name} لشهر {month_name_ar} بمبلغ {paid_amount}."

                # 🔹 Créer un reçu d'annulation
                receipt = Receipt.objects.create(
                    student=student,
                    agent_id=None,
                    total_amount=-paid_amount,  # montant négatif pour indiquer une suppression
                    receipt_date=timezone.now(),
                    created_by=request.user,
                    receipt_description=description
                )

                # 🔹 Créer une transaction d'annulation
                txn = Transaction.objects.create(
                    student=student,
                    agent_id=None,
                    type='minus',
                    month=paiement.month,
                    due_amount=0,
                    paid_amount=paid_amount,
                    remaining_amount=0,
                    date=timezone.now(),
                    description=description,
                    bank_id=bank.id if bank else None,
                    user=request.user
                )

                ReceiptPayment.objects.create(receipt=receipt, transaction=txn)

            return Response({
                "message": " Paiement supprimé avec succès.",
                "bank": bank.id if bank else None,
                "new_balance": str(bank.balance) if bank and hasattr(bank, "balance") else None
            }, status=status.HTTP_200_OK)

        except Paiement.DoesNotExist:
            return Response({"error": "Paiement introuvable."}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"Erreur : {str(e)}"}, status=status.HTTP_400_BAD_REQUEST)

class GarantPaiementViewSet(viewsets.ModelViewSet):
    queryset = GarantPaiement.objects.all()
    serializer_class = GarantPaiementSerializer
    permission_classes = [IsAuthenticated] 

    @action(detail=False, methods=['post'])
    def process_payment(self, request):
        data = request.data
        payments = data.get("payments")
        bank_id = data.get("bank")
        garant_id = data.get("garant")
        account_id = data.get("account")

        if not payments or not garant_id:
            return Response({"error": "Missing data"}, status=400)

        with transaction.atomic():
            garant = Garant.objects.get(id=garant_id)

            # -------------------------------
            # 🔹 COMBINAISON DES DONNÉES
            # -------------------------------
            months = []
            total_due = 0
            total_paid = 0

            for p in payments:
                months.append(p["month"])
                total_due += p["due_amount"]
                total_paid += p["paid_amount"]

            remaining_amount = max(0, total_due - total_paid)
            months_names = [MONTHS_AR.get(m, str(m)) for m in months]
            months_str = ", ".join(str(p["month"]) for p in payments)

            # -------------------------------
            # 🔹 RECEIPT
            # -------------------------------
            receipt = Receipt.objects.create(
                garant=garant,
                agent_id=None,
                account_id=account_id,
                total_amount=total_paid,
                receipt_date=timezone.now(),
                created_by=request.user,
                receipt_description=f"الكافل(ة) {garant.name} سدد(ت) الأشهر: {{ {', '.join(months_names)} }}"

            )

            # -------------------------------
            # 🔹 UNE SEULE TRANSACTION
            # -------------------------------
            txn = Transaction.objects.create(
                garant=garant,
                agent_id=None,
                month=months_str,
                account_id=account_id,
                description=f"الكافل(ة) {garant.name} سدد(ت) الأشهر: {{ {', '.join(months_names)} }}",
                due_amount=total_due,
                paid_amount=total_paid,
                remaining_amount=remaining_amount,
                date=timezone.now(),
                bank_id=bank_id,
                user=request.user
            )

            ReceiptPayment.objects.create(
                receipt=receipt,
                transaction=txn
            )

            # -------------------------------
            # 🔹 GARANT PAIEMENT (par mois)
            # -------------------------------
            for p in payments:
                gp, _ = GarantPaiement.objects.get_or_create(
                    garant=garant,
                    academic_year_id=p.get("academic_year"),
                    month=p["month"],
                    defaults={
                        "due_amount": p["due_amount"],
                        "paid_amount": 0,
                        "remaining_amount": p["due_amount"],
                        "bank_id": bank_id,
                        "user": request.user,
                    }
                )

                gp.paid_amount += p["paid_amount"]
                gp.remaining_amount = max(0, gp.due_amount - gp.paid_amount)
                gp.bank_id = bank_id
                gp.user = request.user
                gp.save()

        return Response({
            "message": "Paiement traité avec succès",
            "receipt_id": receipt.pk,
            "receipt_date": receipt.receipt_date.strftime("%Y-%m-%d | %H:%M:%S"),
            "transactions": txn.description,
            "created_by": request.user.first_name,
        })

class BankAccountViewSet(viewsets.ModelViewSet):
    queryset = BankAccount.objects.all()
    serializer_class = BankAccountSerializer

    def destroy(self, request, *args, **kwargs):
        bank = self.get_object()
        n = bank.transactions.count()
        if n:
            return Response(
                {'detail': f'لا يمكن حذف البنك «{bank.bank_name}» لأنه مرتبط بـ {n} عملية مالية.'},
                status=status.HTTP_400_BAD_REQUEST)
        return super().destroy(request, *args, **kwargs)

    def create(self, request, *args, **kwargs):
        from rest_framework import status as drf_status
        opening_balance = request.data.get('opening_balance')
        opening_type = request.data.get('opening_balance_type', 'plus')

        data = {k: v for k, v in request.data.items()
                if k not in ('opening_balance', 'opening_balance_type')}
        if not data.get('balance'):
            data['balance'] = 0

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        bank = serializer.save()

        if opening_balance:
            try:
                amount = Decimal(str(opening_balance))
                if amount > 0:
                    Transaction.objects.create(
                        bank=bank,
                        paid_amount=amount,
                        type=opening_type,
                        description='الرصيد الافتتاحي',
                        user=request.user,
                        is_opening=True,
                    )
            except Exception:
                pass

        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=drf_status.HTTP_201_CREATED, headers=headers)

class PermissionViewSet(viewsets.ModelViewSet):
    queryset = Permission.objects.all()
    serializer_class = PermissionSerializer

class RolePermissionsView(APIView):
    def get(self, request, role_code):
        try:
            job = Job.objects.get(title=role_code)
        except Job.DoesNotExist:
            return Response({"error": "Role not found"}, status=404)

        serializer = JobSerializer(job)
        return Response(serializer.data)

class PermissionTreeAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        roots = Permission.objects.filter(parent__isnull=True)
        serializer = PermissionTreeSerializer(roots, many=True)
        return Response(serializer.data)

class ReceiptViewSet(viewsets.ModelViewSet):
    queryset = Receipt.objects.all()
    serializer_class = ReceiptSerializer

    def list(self, request, *args, **kwargs):
        qs = Receipt.objects.select_related(
            'student', 'student__classe', 'student__branche',
            'agent', 'garant', 'employee',
            'account', 'account__category',
            'created_by', 'academic_year'
        ).order_by('-receipt_date', '-receipt_id')

        search     = request.query_params.get('search', '').strip()
        date_from  = request.query_params.get('date_from')
        date_to    = request.query_params.get('date_to')
        receipt_id = request.query_params.get('receipt_id', '').strip()

        # Direct receipt-number lookup — bypasses date filters
        if receipt_id:
            qs = qs.filter(receipt_id=receipt_id)
        else:
            if search:
                qs = qs.filter(
                    Q(student__student_name__icontains=search) |
                    Q(agent__agent_name__icontains=search) |
                    Q(garant__name__icontains=search) |
                    Q(employee__full_name__icontains=search) |
                    Q(account__name__icontains=search)
                )

            if date_from:
                qs = qs.filter(receipt_date__gte=date_from)
            elif not date_to and not search:
                # no date filter and no search → default to today only
                from django.utils import timezone
                qs = qs.filter(receipt_date=timezone.localdate())

            if date_to:
                qs = qs.filter(receipt_date__lte=date_to)

        data = []
        for r in qs[:300]:
            data.append({
                'receipt_id': r.receipt_id,
                'receipt_date': r.receipt_date,
                'total_amount': r.total_amount,
                'receipt_description': r.receipt_description,
                'created_by': r.created_by.first_name if r.created_by else '',
                'student': {
                    'id': r.student.id,
                    'student_name': r.student.student_name,
                    'classe': r.student.classe.nom if r.student.classe else '',
                    'branche': r.student.branche.nom if r.student.branche else '',
                } if r.student else None,
                'agent': {
                    'id': r.agent.id,
                    'agent_name': r.agent.agent_name,
                } if r.agent else None,
                'garant': {
                    'id': r.garant.id,
                    'name': r.garant.name,
                } if r.garant else None,
                'employee': {
                    'id': r.employee.id,
                    'full_name': r.employee.full_name,
                    'phone': r.employee.phone,
                    'number': r.employee.number,
                } if r.employee else None,
                'account': {
                    'id': r.account.id,
                    'name': r.account.name,
                    'number': r.account.number,
                    'category_name': r.account.category.name if r.account.category else None,
                } if r.account else None,
            })
        return Response(data)

class ReceiptPaymentViewSet(viewsets.ModelViewSet):
    queryset = ReceiptPayment.objects.all()
    serializer_class = ReceiptPaymentSerializer

class ActivityViewSet(viewsets.ModelViewSet):
    # queryset = Activity.objects.all()
    serializer_class = ActivitySerializer
    def get_queryset(self):
        return (
            Activity.objects
            .annotate(
                students_count=Count("inscription", filter=Q(inscription__dismissed_at__isnull=True))
            )
        )

class DailyAbsenceViewSet(viewsets.ModelViewSet):
    queryset = DailyAbsence.objects.select_related('student', 'student__classe', 'student__branche', 'student__agent').all()
    filter_backends = [DjangoFilterBackend]
    filterset_fields = {
        'date': ['exact', 'gte', 'lte', 'month'],
        'session': ['exact'],
        'justified_absence': ['exact'],
        'student': ['exact'],
        'student__classe': ['exact'],
        'student__branche': ['exact'],
    }

    def get_serializer_class(self):
        if self.action in ('list', 'retrieve'):
            return DailyAbsenceDetailSerializer
        return DailyAbsenceSerializer

    def perform_create(self, serializer):
        absence = serializer.save()
        student = absence.student
        if student and getattr(student, 'agent', None):
            session_label = 'صباحًا' if absence.session == 'صباحًا' else 'مساءً'
            date_str = absence.date.strftime('%Y-%m-%d')
            send_push_to_agent(student.agent, {
                'title': '🔔 غياب جديد',
                'body': f'الطالب {student.student_name} غائب {session_label} — {date_str}',
                'url': '/#/agent-portal/absences',
            })


class StudentFixedAbsenceViewSet(viewsets.ModelViewSet):
    queryset = StudentFixedAbsence.objects.select_related('student', 'student__classe').all()
    serializer_class = StudentFixedAbsenceSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = {
        'student': ['exact'],
        'day': ['exact'],
        'session': ['exact'],
        'student__classe': ['exact'],
    }

class SuspensionViewSet(viewsets.ModelViewSet):
    queryset = Suspension.objects.all()
    serializer_class = SuspensionSerializer

class EmployeeViewSet(viewsets.ModelViewSet):
    # queryset = Employee.objects.all()
    serializer_class = EmployeeSerializer
    permission_classes = [IsAuthenticated]

    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['is_actif', 'job__title']

    def get_queryset(self):
        return self._scoped_queryset().select_related('branche', 'job')

    def _scoped_queryset(self):
        user = self.request.user

        # 🟢 Admin général → tous les employés
        if user.role and user.role.title == 'admin_g':
            return Employee.objects.all()

        # 🟢 Si user a plusieurs branches (ManyToMany)
        if hasattr(user, 'branches') and user.branches.exists():
            return Employee.objects.filter(
                branche__in=user.branches.all()
            )

        # 🟡 Si user a une seule branche (ForeignKey)
        if hasattr(user, 'branche') and user.branche:
            return Employee.objects.filter(
                branch=user.branche
            )

        # 🔴 Aucun accès
        return Employee.objects.none()

    def perform_update(self, serializer):
        old_is_actif = self.get_object().is_actif
        employee = serializer.save()
        if employee.user and employee.is_actif != old_is_actif:
            employee.user.is_active = employee.is_actif
            employee.user.save(update_fields=['is_active'])

    @transaction.atomic
    def perform_create(self, serializer):
        employee = serializer.save()

        # 🔹 Conditions
        if (
            employee.job
            and employee.job.title != "worker"
            and employee.phone
        ):
            # Avoid duplicate users

            user, created = Utilisateur.objects.get_or_create(
                phone=employee.phone,
                defaults={
                    "first_name": employee.full_name,
                    "role": employee.job,
                    "is_active": True,
                }
            )

            # 🔐 ALWAYS ensure password is set
            user.set_password(employee.phone)
            user.classe = employee.classe

            user.save()

            # ✅ Set ManyToMany AFTER save
            if employee.branche:
                user.branches.set([employee.branche])
            employee.user = user
            employee.save()

    @action(detail=True, methods=['post'], url_path='activate')
    def activate_employee(self, request, pk=None):
        """
        POST /api/employees/{id}/activate/
        {
            "subscription_date": "2025-11-03"
        }
        ➤ Réactive un employé et met à jour la date d'abonnement (تاريخ العودة للعمل)
        """
        try:
            employee = self.get_object()
        except Employee.DoesNotExist:
            return Response({"success": False, "message": "الموظف غير موجود."}, status=404)

        if employee.is_actif:
            return Response({"success": False, "message": "الموظف نشط بالفعل."}, status=400)

        # 🔹 Lire la date saisie
        date_str = request.data.get("subscription_date")
        if not date_str:
            return Response(
                {"success": False, "message": "يرجى إدخال تاريخ العودة إلى العمل."},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            new_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            return Response(
                {"success": False, "message": "تاريخ غير صالح."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # 🔹 Mise à jour
        employee.is_actif = True
        employee.subscription_date = new_date
        if employee.user:
            employee.user.is_active = True
            employee.user.save(update_fields=["is_active"])
        employee.save(update_fields=["is_actif", "subscription_date"])

        return Response(
            {
                "success": True,
                "message": f"تم إعادة تفعيل {employee.full_name} بتاريخ {new_date}."
            },
            status=status.HTTP_200_OK
        )

    @action(detail=True, methods=['get'], url_path='contract')
    def contract_pdf_view(self, request, pk=None):
        """GET /api/employees/{id}/contract/ → returns PDF file."""
        employee = self.get_object()
        try:
            pdf_bytes = generate_contract_pdf(employee)
        except Exception as e:
            return Response({"error": str(e)}, status=500)
        filename = f"contract_{employee.id}_{employee.full_name.replace(' ', '_')}.pdf"
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{filename}"'
        return response

    @action(detail=True, methods=['post'], url_path='dismiss')
    def dismiss_employee(self, request, pk=None):
        """
        POST /api/employees/{id}/dismiss/
        {
        "date": "2025-11-02",
        "confirm": true|false
        }

        ➤ Si confirm=False → calcule المستحقات فقط (prévisualisation)
        ➤ Si confirm=True  → désactive l’employé et enregistre le montant dans balance
        """
        try:
            employee = self.get_object()
        except Employee.DoesNotExist:
            return Response({"success": False, "message": "الموظف غير موجود."}, status=404)

        # 🔹 Lire la date
        date_str = request.data.get("date")
        if not date_str:
            return Response({"success": False, "message": "يرجى إدخال تاريخ الفصل."}, status=400)

        try:
            dismiss_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            return Response({"success": False, "message": "تاريخ غير صالح."}, status=400)

        # 🔹 Trouver l’année académique correspondante
        current_year = (
            AcademicYear.objects
            .order_by("-start_date")
            .first()
        )
        if not current_year:
            return Response({"success": False, "message": "لا توجد سنة مالية حالية."}, status=400)

        month = dismiss_date.month

        # 🔹 Vérifier si le salaire du mois est déjà payé
        month_paid = SalaryPayment.objects.filter(
            employee=employee, academic_year=current_year, month=month
        ).exists()

        current_month_salary = Decimal("0.00")
        if not month_paid:
            days_in_month = 30
            # If the employee was hired this same month, count from their start day
            sub = employee.subscription_date
            if sub and sub.month == dismiss_date.month and sub.year == dismiss_date.year:
                worked_days = max(dismiss_date.day - sub.day, 0)
            else:
                worked_days = dismiss_date.day
            prorata = Decimal(worked_days) / Decimal(days_in_month)
            current_month_salary = (employee.salary or Decimal("0.00")) * prorata

        total_due = (employee.balance or Decimal("0.00")) + current_month_salary

        # 🔹 Mode prévisualisation ou confirmation
        confirm = str(request.data.get("confirm", "false")).lower() == "true"

        if confirm:
            # ✅ On enregistre le solde et on désactive
            with transaction.atomic():
                employee.balance = total_due
                employee.is_actif = False
                if employee.user:
                    employee.user.is_active = False
                    employee.user.save(update_fields=["is_active"])
                employee.save(update_fields=["balance", "is_actif"])

            return Response({
                "success": True,
                "message": f"تم فصل الموظف {employee.full_name} بتاريخ {dismiss_date}.",
                "data": {
                    "employee": employee.full_name,
                    "new_balance": float(total_due),
                    "dismiss_date": dismiss_date.strftime("%Y-%m-%d"),
                    "month": month,
                    "academic_year": current_year.year
                }
            }, status=200)

        # 🟡 Sinon, simple prévisualisation
        return Response({
            "success": True,
            "preview": True,
            "data": {
                "employee": employee.full_name,
                "balance": float(employee.balance or 0),
                "current_month_salary": float(current_month_salary),
                "total_due": float(total_due),
                "month": month,
                "academic_year": current_year.year,
                "dismiss_date": dismiss_date.strftime("%Y-%m-%d"),
            }
        }, status=200)

class PaiementTransationsViewSet(viewsets.ModelViewSet):
    queryset = PaiementTransations.objects.all()
    serializer_class = PaiementTransationsSerializer

class SalaryPaymentViewSet(viewsets.ModelViewSet):
    queryset = SalaryPayment.objects.all()
    serializer_class = SalaryPaymentSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        year = self.request.query_params.get('year')
        month = self.request.query_params.get('month')
        if year:
            qs = qs.filter(academic_year__year=year)
        if month:
            qs = qs.filter(month=month)
        return qs

    @action(detail=False, methods=['post'], url_path='process')
    def process_month(self, request):

        year_name = request.data.get("year")
        month = request.data.get("month")
        employees_data = request.data.get("employees", [])

        if not year_name or not month:
            return Response(
                {"success": False, "message": "يجب تحديد السنة والشهر."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            academic_year = AcademicYear.objects.get(year=year_name)
        except AcademicYear.DoesNotExist:
            return Response(
                {"success": False, "message": "السنة الأكاديمية غير موجودة."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if not employees_data:
            return Response(
                {"success": False, "message": "لم يتم تحديد أي موظف."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        created, skipped = 0, 0

        with transaction.atomic():
            for e in employees_data:
                emp_id = e.get("id")
                amount = Decimal(str(e.get("amount", 0)))

                if amount <= 0:
                    skipped += 1
                    continue

                try:
                    emp = Employee.objects.select_for_update().get(
                        id=emp_id,
                        is_actif=True
                    )
                except Employee.DoesNotExist:
                    skipped += 1
                    continue

                try:
                    obj, created_flag = SalaryPayment.objects.get_or_create(
                        employee=emp,
                        academic_year=academic_year,
                        month=month,
                        defaults={
                            "amount": amount,
                            "note": f"Paiement manuel mois {month}",
                        },
                    )

                    if created_flag:
                        # Update employee balance safely (atomic)
                        Employee.objects.filter(id=emp.id).update(
                            balance=F('balance') + amount
                        )
                        month_number = int(month)  # si month vient en string
                        month_name_ar = MONTHS_AR.get(month_number, month)
                        # Création transaction
                        trans_obj = Transaction(
                            employee=emp,
                            paid_amount=amount,
                            due_amount=0,
                            remaining_amount=0,
                            month=month,
                            description=f"صرف راتب شهر {month_name_ar} للسنة {year_name}",
                            type="plus",
                            user=request.user,
                            is_paiy_month=True,
                        )
                        trans_obj._skip_signal = True 
                        trans_obj.save()
                        created += 1

                    else:
                        skipped += 1

                except IntegrityError:
                    skipped += 1

        msg = f"تمت معالجة الرواتب لشهر {month} للسنة {year_name}."
        if skipped:
            msg += f" تم تخطي {skipped} موظف (مسجل مسبقاً أو غير صالح)."

        return Response({"success": True, "message": msg})

def archived_in_class_q(classe_id):
    """Archived reports of a class: the class frozen at archive time; rows archived
    before that snapshot existed fall back to the student's current class."""
    return Q(classe_id=classe_id) | Q(classe__isnull=True, student__classe_id=classe_id)


def archive_snapshot(classe_id):
    """Fields frozen on archive: the class and its branch."""
    classe = Classe.objects.filter(pk=classe_id).first()
    return {'classe_id': classe.id if classe else None,
            'branche_id': classe.branche_id if classe else None}


def mark_moved(item, student, classe_id):
    """Archived row of a student moved since to another class: say where they are now."""
    if student is not None and student.classe_id and str(student.classe_id) != str(classe_id):
        item['current_classe'] = getattr(student.classe, 'nom', None)
        item['current_branche'] = getattr(student.branche, 'nom', None) if student.branche_id else None


class MonthlyReportViewSet(viewsets.ModelViewSet):
    queryset = MonthlyReport.objects.all()
    serializer_class = MonthlyReportSerializer
    
    def get_queryset(self):
        queryset = super().get_queryset()
        student_id = self.request.query_params.get('student_id')
        month = self.request.query_params.get('month')
        year = self.request.query_params.get('year')

        if student_id and month and year:
            queryset = queryset.filter(
                student_id=student_id,
                month=month,
                year=year
            )
        return queryset

    @action(detail=False, methods=['get'], url_path='bulk-get')
    def bulk_get(self, request):

        classe_id = request.query_params.get('classe')
        month = request.query_params.get('month')
        year = request.query_params.get('year')
        student_id = request.query_params.get('student')

        month_num = MONTHS_AR_REVERSE.get(month)
        prev_month, prev_year = get_previous_month_and_year(month, year)

        # Is this month already archived?
        is_archived = MonthlyReport.objects.filter(
            archived_in_class_q(classe_id), month=month, year=year, is_archived=True
        ).exists()

        # =========================
        # BASE FILTER
        # =========================
        base_filter = {
            "month": month,
            "year": year
        }

        prev_filter = {
            "student__classe_id": classe_id,
            "month": prev_month,
            "year": prev_year
        }

        # Use actual date range from AcademicYear to avoid currentYear string inconsistencies
        try:
            ay = AcademicYear.objects.get(year=year)
            absence_filter = {
                "student__classe_id": classe_id,
                "date__month": month_num,
                "date__gte": ay.start_date,
                "date__lte": ay.end_date,
            }
        except AcademicYear.DoesNotExist:
            absence_filter = {
                "student__classe_id": classe_id,
                "date__month": month_num,
                "currentYear": year,
            }

        # =========================
        # APPLY STUDENT FILTER
        # =========================
        if student_id:
            base_filter["student_id"] = student_id
            prev_filter["student_id"] = student_id
            absence_filter["student_id"] = student_id

        # -------- CURRENT REPORTS --------
        if is_archived:
            # frozen list: students archived in this class, even if moved since
            reports_qs = MonthlyReport.objects.filter(
                archived_in_class_q(classe_id), is_archived=True, **base_filter)
            archived_ids = list(reports_qs.values_list('student_id', flat=True))
            for f in (prev_filter, absence_filter):
                f.pop("student__classe_id", None)
                f["student_id__in"] = archived_ids
        else:
            # live list; months archived in another class stay in that class's archive
            reports_qs = MonthlyReport.objects.filter(
                student__classe_id=classe_id, **base_filter).exclude(is_archived=True)
        reports_qs = reports_qs.select_related('student', 'student__classe', 'student__branche')

        # -------- SERIALIZE ONCE --------
        serialized_data = MonthlyReportSerializer(reports_qs, many=True).data

        # -------- MAP REPORTS --------
        reports_map = {r.id: r for r in reports_qs}

        # -------- PREVIOUS REPORTS --------
        prev_reports = MonthlyReport.objects.filter(**prev_filter)
        prev_map = {r.student_id: r for r in prev_reports}

        # -------- ABSENCES --------
        absences = (
            DailyAbsence.objects
            .filter(**absence_filter)
            .values('student_id')
            .annotate(total_absence=Count('id'))
        )

        absence_map = {
            a['student_id']: a['total_absence']
            for a in absences
        }

        data = []

        # =========================
        # LOOP (LIGHTWEIGHT)
        # =========================
        for item in serialized_data:

            report = reports_map.get(item['id'])
            prev_report = prev_map.get(report.student_id)

            # -------- PREVIOUS LEVEL --------
            if prev_report:
                item['previous_level'] = prev_report.current_level

                if not item.get('memorization_amount'):
                    item['memorization_amount'] = prev_report.memorization_amount

                if not item.get('thmn'):
                    item['thmn'] = prev_report.thmn

                if not item.get('ahzab'):
                    item['ahzab'] = prev_report.ahzab
            else:
                item['previous_level'] = None

            # -------- PROGRESS --------
            try:

                item['progress'] = calculate_progress(report, prev_report)

            except Exception as e:
                print("Progress error:", str(e))
                item['progress'] = None

            # -------- ABSENCE --------
            item['absence'] = absence_map.get(report.student_id, 0)

            # -------- STUDENT INFO (for suspended students) --------
            item['student_name'] = report.student.student_name
            item['student_etat'] = report.student.etat
            if is_archived:
                mark_moved(item, report.student, classe_id)

            data.append(item)

        # =========================
        # FALLBACK: no current-month reports yet → pre-fill from previous month
        # This happens when opening a fresh month for the first time.
        # =========================
        if not data and prev_map:
            for prev_report in prev_map.values():
                student = prev_report.student
                data.append({
                    'id': None,
                    'student': student.id,
                    'student_name': student.student_name,
                    'student_etat': student.etat,
                    'month': month,
                    'year': year,
                    'previous_level': prev_report.current_level,
                    'current_level': '',
                    'memorization_amount': prev_report.memorization_amount,
                    'ahzab': prev_report.ahzab,
                    'thmn': prev_report.thmn,
                    'progress': None,
                    'absence': absence_map.get(student.id, 0),
                    'remarks': '',
                })

        return Response({'reports': data, 'is_archived': is_archived})

    @action(detail=False, methods=['post'], url_path='bulk-archive')
    def bulk_archive(self, request):
        classe_id = request.data.get('classe')
        month = request.data.get('month')
        year = request.data.get('year')

        # Archive only records that have actual saved content (current_level or ahzab set)
        updated = MonthlyReport.objects.filter(
            student__classe_id=classe_id,
            month=month,
            year=year,
            is_archived=False,
        ).exclude(
            current_level__isnull=True,
            ahzab__isnull=True,
            memorization_amount__isnull=True,
        ).update(is_archived=True, **archive_snapshot(classe_id))

        return Response({'archived': updated})

    @action(detail=False, methods=['post'], url_path='bulk-unarchive')
    def bulk_unarchive(self, request):
        classe_id = request.data.get('classe')
        month = request.data.get('month')
        year = request.data.get('year')
        updated = MonthlyReport.objects.filter(
            archived_in_class_q(classe_id), month=month, year=year, is_archived=True,
        ).update(is_archived=False)
        return Response({'unarchived': updated})

    @action(detail=False, methods=['post'], url_path='bulk-save')
    def bulk_save(self, request):
        reports = request.data
        created = 0
        updated = 0
        saved_reports = []

        # archived months are frozen: never overwritten (e.g. from a student's new class)
        frozen = set(MonthlyReport.objects.filter(
            is_archived=True,
            student_id__in=[d.get('student') for d in reports],
        ).values_list('student_id', 'month', 'year'))

        with transaction.atomic():
            for data in reports:
                if (int(data['student']), data['month'], str(data['year'])) in frozen:
                    continue

                obj, is_created = MonthlyReport.objects.update_or_create(
                    student_id=data['student'],
                    month=data['month'],
                    year=data['year'],
                    defaults={
                        'ahzab': data.get('ahzab', 0),
                        'thmn': data.get('thmn', 0),
                        'memorization_amount': data['memorization_amount'],
                        'previous_level': data['previous_level'],
                        'current_level': data['current_level'],
                        'progress': data['progress'],
                        'absence': data['absence'],
                        'remarks': data['remarks'],
                    }
                )

                created += int(is_created)
                updated += int(not is_created)

                saved_reports.append(obj)

        # -------- نفس منطق bulk_get --------
        if not saved_reports:
            return Response({"created": 0, "updated": 0, "data": []})
        classe_id = saved_reports[0].student.classe_id
        month = saved_reports[0].month
        year = saved_reports[0].year

        month_num = MONTHS_AR_REVERSE.get(month)

        # prev_month_num = 12 if month_num == 1 else month_num - 1
        # prev_month = MONTHS_AR[prev_month_num]
        prev_month, prev_year = get_previous_month_and_year(month, year)
        prev_reports = MonthlyReport.objects.filter(
            student__classe_id=classe_id,
            month=prev_month,
            year=prev_year  # fixed: was `year` (current), must use prev_year
        )

        prev_map = {r.student_id: r for r in prev_reports}

        absences = (
            DailyAbsence.objects
            .filter(
                student__classe_id=classe_id,
                date__month=month_num,
                currentYear=year
            )
            .values('student_id')
            .annotate(total_absence=Count('id'))
        )

        absence_map = {a['student_id']: a['total_absence'] for a in absences}

        result = []

        for report in saved_reports:

            serialized = MonthlyReportSerializer(report).data

            prev_report = prev_map.get(report.student_id)

            try:
                serialized['progress'] = calculate_progress(report, prev_report)
            except Exception as e:
                print("Progress error:", str(e))
                serialized['progress'] = None

            serialized['absence'] = absence_map.get(report.student_id, 0)

            result.append(serialized)

        return Response({
            "created": created,
            "updated": updated,
            "data": result
        }, status=status.HTTP_200_OK)

def get_evaluation_final(result):
    try:
        r = float(result)
    except (TypeError, ValueError):
        return ''
    if r >= 18:  return 'ممتاز جدا'
    if r >= 16:  return 'ممتاز'
    if r >= 14:  return 'جيد جدا'
    if r >= 10:  return 'جيد'
    if r >= 8:   return 'لا بأس'
    if r >= 6:   return 'ضعيف'
    if r >= 1:   return 'ضعيف جدا'
    return ''


class EvaluationPeriodViewSet(viewsets.ModelViewSet):
    queryset = EvaluationPeriod.objects.select_related('academic_year').all()
    serializer_class = EvaluationPeriodSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        year_id = self.request.query_params.get('academic_year')
        if year_id:
            qs = qs.filter(academic_year_id=year_id)
        return qs


class EvaluationResultViewSet(viewsets.ModelViewSet):
    queryset = EvaluationResult.objects.all()
    serializer_class = EvaluationResultSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        student_id = self.request.query_params.get('student_id')
        period_id  = self.request.query_params.get('period')
        if student_id and period_id:
            queryset = queryset.filter(student_id=student_id, period_id=period_id)
        return queryset

    @action(detail=False, methods=['get'], url_path='ranking')
    def ranking(self, request):
        period_id = request.query_params.get('period')
        branch_id = request.query_params.get('branch')

        qs = EvaluationResult.objects.select_related(
            'student', 'student__classe', 'student__branche', 'user', 'period'
        )

        if period_id:
            qs = qs.filter(period_id=period_id)
        if branch_id:
            qs = qs.filter(student__branche_id=branch_id)

        qs = qs.exclude(result__isnull=True).exclude(result='')

        data = []
        for ev in qs:
            try:
                grade = float(ev.result)
            except (TypeError, ValueError):
                continue
            data.append({
                'name': ev.student.student_name,
                'branch': ev.student.branche.nom if ev.student.branche else '',
                'branch_id': ev.student.branche_id,
                'section': ev.student.classe.nom if ev.student.classe else '',
                'section_id': ev.student.classe_id,
                'evaluator': ev.user.first_name if ev.user else '',
                'grade': grade,
                'evaluation_final': ev.evaluation_final or '',
                'period': ev.period.name if ev.period else '',
                'period_id': ev.period_id,
            })

        return Response(data)

    @staticmethod
    def _archived_in_class_q(classe_id):
        """Archived results of a class: the class frozen at archive time; old rows archived
        before that snapshot existed fall back to the student's current class."""
        return Q(classe_id=classe_id) | Q(classe__isnull=True, student__classe_id=classe_id)

    @action(detail=False, methods=['get'], url_path='bulk-get')
    def bulk_get(self, request):
        classe_id  = request.query_params.get('classe')
        period_id  = request.query_params.get('period')
        student_id = request.query_params.get('student')
        start_date = request.query_params.get('start_date')  # YYYY-MM-DD
        end_date   = request.query_params.get('end_date')    # YYYY-MM-DD

        archived_qs = EvaluationResult.objects.filter(
            self._archived_in_class_q(classe_id), period_id=period_id, is_archived=True)
        is_archived = archived_qs.exists() if not student_id else False

        if is_archived:
            # frozen list: students archived in this class, even if moved since
            reports_qs = archived_qs
        else:
            # live list; results archived in another class stay in that class's archive
            reports_qs = (EvaluationResult.objects
                          .filter(student__classe_id=classe_id, period_id=period_id)
                          .exclude(is_archived=True))
        if student_id:
            reports_qs = reports_qs.filter(student_id=student_id)

        reports_qs = reports_qs.select_related('student', 'student__classe', 'student__branche', 'period').order_by('-result')
        data = list(EvaluationResultSerializer(reports_qs, many=True).data)

        # where each archived student is now (shown when moved to another class/branch)
        if is_archived:
            now = {r.student_id: r.student for r in reports_qs}
            for item in data:
                st = now.get(item['student'])
                if st is not None and st.classe_id and str(st.classe_id) != str(classe_id):
                    item['current_classe'] = getattr(st.classe, 'nom', None)
                    item['current_branche'] = getattr(st.branche, 'nom', None) if st.branche_id else None

        # ---- absence count per student in the requested date range ----
        if start_date and end_date:
            abs_filter = {
                "student_id__in": [item['student'] for item in data] if is_archived else None,
                "date__range": (start_date, end_date),
            }
            if not is_archived:
                abs_filter.pop("student_id__in")
                abs_filter["student__classe_id"] = classe_id
            if student_id:
                abs_filter["student_id"] = student_id

            absence_qs = (
                DailyAbsence.objects
                .filter(**abs_filter)
                .values('student_id')
                .annotate(total=Count('id'))
            )
            absence_map = {a['student_id']: a['total'] for a in absence_qs}

            for item in data:
                item['absence_count'] = absence_map.get(item['student'], 0)

        return Response({'reports': data, 'is_archived': is_archived})

    @action(detail=False, methods=['post'], url_path='bulk-archive')
    def bulk_archive(self, request):
        classe_id = request.data.get('classe')
        period_id = request.data.get('period')
        classe = Classe.objects.filter(pk=classe_id).first()
        # freeze the class + branch of every result being archived
        updated = EvaluationResult.objects.filter(
            student__classe_id=classe_id, period_id=period_id, is_archived=False,
        ).filter(
            Q(evaluation__isnull=False) & ~Q(evaluation='') |
            Q(elhasila__isnull=False) & ~Q(elhasila='') |
            Q(progress__isnull=False) & ~Q(progress='')
        ).update(is_archived=True, classe_id=classe_id,
                 branche_id=classe.branche_id if classe else None)
        return Response({'archived': updated})

    @action(detail=False, methods=['post'], url_path='bulk-unarchive')
    def bulk_unarchive(self, request):
        classe_id = request.data.get('classe')
        period_id = request.data.get('period')
        updated = EvaluationResult.objects.filter(
            self._archived_in_class_q(classe_id), period_id=period_id, is_archived=True,
        ).update(is_archived=False)
        return Response({'unarchived': updated})

    @action(detail=False, methods=['post'], url_path='bulk-save')
    def bulk_save(self, request):
        reports = request.data
        created = 0
        updated = 0
        saved_reports = []

        # archived results are frozen: never overwritten (e.g. from a student's new class)
        frozen = set(EvaluationResult.objects.filter(
            is_archived=True,
            student_id__in=[d.get('student') for d in reports],
        ).values_list('student_id', 'period_id'))

        with transaction.atomic():
            for data in reports:
                if (int(data['student']), int(data['period'])) in frozen:
                    continue
                try:
                    result = float(data.get('evaluation') or 0) \
                           + float(data.get('elhasila')  or 0) \
                           + float(data.get('progress')  or 0)
                except (TypeError, ValueError):
                    result = 0

                evaluation_final = get_evaluation_final(result)

                obj, is_created = EvaluationResult.objects.update_or_create(
                    student_id=data['student'],
                    period_id=data['period'],
                    defaults={
                        'evaluation':       data.get('evaluation', ''),
                        'elhasila':         data.get('elhasila', ''),
                        'progress':         data.get('progress', ''),
                        'result':           result,
                        'evaluation_final': evaluation_final,
                        'user':             self.request.user,
                    }
                )

                created += int(is_created)
                updated += int(not is_created)
                saved_reports.append(obj)

        if not saved_reports:
            return Response({"created": 0, "updated": 0, "data": []})

        result_data = [EvaluationResultSerializer(r).data for r in saved_reports]
        return Response({"created": created, "updated": updated, "data": result_data}, status=status.HTTP_200_OK)

class QuarterlyReportViewSet(viewsets.ModelViewSet):
    queryset = QuarterlyReport.objects.all()
    serializer_class = QuarterlyReportSerializer
    
    def get_queryset(self):
        queryset = super().get_queryset()
        student_id = self.request.query_params.get('student_id')
        quarter = self.request.query_params.get('quarter')
        year = self.request.query_params.get('year')

        if student_id and quarter and year:
            queryset = queryset.filter(
                student_id=student_id,
                quarter=quarter,
                year=year
            )
        return queryset

    @action(detail=False, methods=['get'], url_path='bulk-get')
    def bulk_get(self, request):
        import re as _re

        def safe_float(val):
            if not val:
                return 0
            try:
                return float(val)
            except (ValueError, TypeError):
                m = _re.match(r'[\d.]+', str(val).strip())
                return float(m.group()) if m else 0

        def safe_int(val):
            if not val:
                return 0
            try:
                return int(val)
            except (ValueError, TypeError):
                m = _re.match(r'\d+', str(val).strip())
                return int(m.group()) if m else 0

        classe_id = request.query_params.get('classe')
        quarter = request.query_params.get('quarter')
        year = request.query_params.get('year')
        student_id = request.query_params.get('student')

        if not student_id and not classe_id:
            return Response({"error": "classe or student is required"}, status=400)

        months = QUARTER_MONTHS.get(quarter, [])

        archived_qs = QuarterlyReport.objects.filter(
            archived_in_class_q(classe_id), quarter=quarter, year=year, is_archived=True)
        is_archived = archived_qs.exists() if not student_id else False

        # =========================
        # STUDENTS + QUARTERLY REPORTS
        # =========================
        quarterly_reports = QuarterlyReport.objects.filter(
            quarter=quarter,
            year=year
        )

        if student_id:
            students = Etudiant.objects.filter(id=student_id)
            quarterly_reports = quarterly_reports.filter(student_id=student_id)
        elif is_archived:
            # frozen list: students archived in this class, even if moved since
            quarterly_reports = archived_qs
            students = Etudiant.objects.filter(id__in=archived_qs.values('student_id'))
        else:
            # live list; quarters archived in another class stay in that class's archive
            students = Etudiant.objects.filter(classe_id=classe_id)
            quarterly_reports = quarterly_reports.filter(
                student__classe_id=classe_id).exclude(is_archived=True)
        students = students.select_related('classe', 'branche')

        quarter_map = {q.student_id: q for q in quarterly_reports}

        data = []

        # =========================
        # LOOP STUDENTS
        # =========================
        for student in students:

            monthly_reports = MonthlyReport.objects.filter(
                student=student,
                month__in=months,
                year=year
            )

            report_map = {r.month: r for r in monthly_reports}

            month_values = []

            # =========================
            # MONTH LOOP (CLEAN)
            # =========================
            for m in months:
                r = report_map.get(m)

                ahzab = safe_float(r.ahzab) if r else 0
                thmn = safe_float(r.thmn) if r else 0
                absence = safe_int(r.absence) if r else 0

                month_values.append({
                    "ahzab": ahzab,
                    "thmn": thmn,
                    "absence": absence
                })

            # ensure 3 months
            while len(month_values) < 3:
                month_values.append({
                    "ahzab": 0,
                    "thmn": 0,
                    "absence": 0
                })

            # =========================
            # FORMAT FUNCTION
            # =========================
            def format_progress(ahzab, thmn):
                ahzab = safe_float(ahzab)
                thmn = safe_float(thmn)

                max_thmn = 60 * 8  # 480 thmn

                total = (ahzab * 8) + thmn
                if total > max_thmn:
                    total = max_thmn

                # re-convert after limit
                ahzab = int(total // 8)
                thmn = total % 8

                parts = []

                if ahzab:
                    parts.append("حزب" if ahzab == 1 else f"{ahzab} حزب")

                if thmn:
                    thmn_str = f"{thmn:.10g}"
                    parts.append(f"{thmn_str} ثمن")

                return " و ".join(parts) if parts else "0"

            # =========================
            # TOTAL (SUM of all months)
            # =========================
            last = month_values[2]

            total_ahzab = sum(m["ahzab"] for m in month_values)
            total_thmn = sum(m["thmn"] for m in month_values)

            # =========================
            # QUARTER REPORT
            # =========================
            q_report = quarter_map.get(student.id)

            data.append({
                "student": student.id,
                "student_name": student.student_name,
                "student_etat": student.etat,

                # MONTHS
                "month_1_income": format_progress(month_values[0]["ahzab"], month_values[0]["thmn"]),
                "month_1_absence": month_values[0]["absence"],

                "month_2_income": format_progress(month_values[1]["ahzab"], month_values[1]["thmn"]),
                "month_2_absence": month_values[1]["absence"],

                "month_3_income": format_progress(month_values[2]["ahzab"], month_values[2]["thmn"]),
                "month_3_absence": month_values[2]["absence"],

                # TOTAL
                "total_income": format_progress(total_ahzab, total_thmn),
                "total_absence": sum(m["absence"] for m in month_values),

                # QUARTER DATA
                "total_ahzab": format_progress(last["ahzab"], last["thmn"]),
                "extra": q_report.extra or "" if q_report else "",
                "remarks": q_report.remarks or "" if q_report else ""
            })
            if is_archived:
                mark_moved(data[-1], student, classe_id)

        # =========================
        # RESPONSE
        # =========================
        if student_id:
            return Response(data[0] if data else {})

        return Response({'reports': data, 'is_archived': is_archived})

    @action(detail=False, methods=['post'], url_path='bulk-archive')
    def bulk_archive(self, request):
        from django.db.models import Q
        classe_id = request.data.get('classe')
        quarter = request.data.get('quarter')
        year = request.data.get('year')
        updated = QuarterlyReport.objects.filter(
            student__classe_id=classe_id, quarter=quarter, year=year, is_archived=False,
        ).filter(
            Q(total_ahzab__gt=0) |
            Q(extra__isnull=False) & ~Q(extra='') |
            Q(remarks__isnull=False) & ~Q(remarks='')
        ).update(is_archived=True, **archive_snapshot(classe_id))
        return Response({'archived': updated})

    @action(detail=False, methods=['post'], url_path='bulk-unarchive')
    def bulk_unarchive(self, request):
        classe_id = request.data.get('classe')
        quarter = request.data.get('quarter')
        year = request.data.get('year')
        updated = QuarterlyReport.objects.filter(
            archived_in_class_q(classe_id), quarter=quarter, year=year, is_archived=True,
        ).update(is_archived=False)
        return Response({'unarchived': updated})

    @action(detail=False, methods=['post'], url_path='bulk-save')
    def bulk_save(self, request):
        reports = request.data

        created = 0
        updated = 0
        saved_reports = []

        def safe_int(value):
            try:
                return int(float(str(value).replace(',', '.')))
            except:
                return 0

        # archived quarters are frozen: never overwritten (e.g. from a student's new class)
        frozen = set(QuarterlyReport.objects.filter(
            is_archived=True,
            student_id__in=[d.get('student') for d in reports],
        ).values_list('student_id', 'quarter', 'year'))

        with transaction.atomic():
            for data in reports:
                try:
                    if (int(data['student']), data['quarter'], str(data['year'])) in frozen:
                        continue
                    obj, is_created = QuarterlyReport.objects.update_or_create(
                        student_id=data['student'],
                        quarter=data['quarter'],
                        year=data['year'],
                        defaults={
                            "total_ahzab": safe_int(data.get("total_ahzab", 0)),
                            "extra": data.get("extra", ""),
                            "remarks": data.get("remarks", "")
                        }
                    )

                    created += int(is_created)
                    updated += int(not is_created)
                    saved_reports.append(obj)

                except Exception as e:
                    print("Bulk save error:", e)

        serializer = QuarterlyReportSerializer(saved_reports, many=True)

        return Response({
            "created": created,
            "updated": updated,
            "data": serializer.data
        }, status=status.HTTP_200_OK)

class UtilisateurViewSet(viewsets.ModelViewSet):
    queryset = (Utilisateur.objects.select_related('role', 'employee')
                .prefetch_related('branches', 'extra_roles', 'role__permissions', 'extra_roles__permissions'))
    serializer_class = UtilisateurSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = UtilisateurFilter

    @action(detail=True, methods=['post'], url_path='change-password')
    def change_password(self, request, pk=None):
        user = self.get_object()

        current_password = request.data.get('current_password')
        new_password = request.data.get('new_password')

        # 🔒 تحقق من وجود البيانات
        if not current_password or not new_password:
            return Response(
                {"detail": "البيانات غير مكتملة"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # 🔑 تحقق من كلمة المرور الحالية
        if not user.check_password(current_password):
            return Response(
                {"detail": "كلمة المرور الحالية غير صحيحة"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # 🔁 تحديث كلمة المرور
        user.set_password(new_password)
        user.save()

        return Response(
            {"detail": "تم تحديث كلمة المرور بنجاح"},
            status=status.HTTP_200_OK
        )

    @action(detail=True, methods=['post'], url_path='first-login-change-password',
            permission_classes=[IsAuthenticated], throttle_classes=[ScopedRateThrottle])
    def first_login_change_password(self, request, pk=None):
        # Sécurité : seulement l'utilisateur connecté, pour son propre compte,
        # et seulement s'il doit encore changer son mot de passe.
        user = request.user
        if str(pk) != str(user.pk):
            return Response({"detail": "غير مسموح"}, status=status.HTTP_403_FORBIDDEN)
        if not getattr(user, 'must_change_password', False):
            return Response({"detail": "تم تغيير كلمة المرور سابقاً"}, status=status.HTTP_400_BAD_REQUEST)
        new_password = request.data.get('new_password', '')

        if not new_password or not str(new_password).isdigit() or len(str(new_password)) != 4:
            return Response(
                {"detail": "يجب أن تكون كلمة المرور الجديدة 4 أرقام"},
                status=status.HTTP_400_BAD_REQUEST
            )

        user.set_password(str(new_password))
        user.must_change_password = False
        user.save()

        return Response(
            {"detail": "تم تحديث كلمة المرور بنجاح"},
            status=status.HTTP_200_OK
        )

class MyTokenObtainPairView(TokenObtainPairView):
    serializer_class = MyTokenObtainPairSerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'login'

    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response['Pragma'] = 'no-cache'
        response['Age'] = '0'
        return response

class AcademicYearViewSet(viewsets.ModelViewSet):
    """Full CRUD for AcademicYear (list, retrieve, create, update, delete)."""
    queryset         = AcademicYear.objects.all()
    serializer_class = AcademicYearSerializer
    lookup_field     = "id"

    def destroy(self, request, *args, **kwargs):
        year = self.get_object()
        if Paiement.objects.filter(academic_year=year).exists():
            return Response(
                {'detail': 'لا يمكن حذف هذه السنة لأنها تحتوي على تسجيلات (مدفوعات).'},
                status=status.HTTP_400_BAD_REQUEST
            )
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=['post'], url_path='activate')
    def activate(self, request, id=None):
        with transaction.atomic():
            AcademicYear.objects.all().update(is_active=False)
            year = self.get_object()
            year.is_active = True
            year.save()
        return Response(AcademicYearSerializer(year).data)

class RegisterUserView(generics.CreateAPIView):
    # Sécurité : création de comptes réservée aux administrateurs (is_staff)
    serializer_class = UtilisateurRegisterSerializer
    permission_classes = [IsAdminUser]

class BankTransferView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = BankTransferSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data
        from_account = data.get("source_type") == "account"
        if from_account:
            source = Account.objects.get(id=data["source_account_id"])
            src_label = f"الحساب {source.name} ({source.number or '—'})"
        else:
            source = BankAccount.objects.get(id=data["source_bank_id"])
            src_label = f"حساب {source.bank_name} ({source.account_number})"
        to_account = data.get("destination_type") == "account"
        if to_account:
            destination = Account.objects.get(id=data["destination_account_id"])
            dest_label = f"الحساب {destination.name} ({destination.number or '—'})"
        else:
            destination = BankAccount.objects.get(id=data["destination_bank_id"])
            dest_label = f"حساب {destination.bank_name} ({destination.account_number})"
        amount = data["amount"]
        desc_extra = data.get("description", "")

        description = (
            f"نقل الأموال من {src_label} "
            f"إلى {dest_label}"
        )
        if desc_extra:
            description += f" {{ {desc_extra} }}"

        import uuid
        ref = str(uuid.uuid4())

        with db_transaction.atomic():

            # 🔻 Transaction débit (source): a bank, or an account (no bank: not cash)
            Transaction.objects.create(
                **({"account": source} if from_account else {"bank": source}),
                paid_amount=amount,
                type="minus",
                description=description,
                user=request.user,
                transfer_ref=ref,
            )

            # 🔺 Transaction crédit (destination): a bank, or an account (no bank: not cash)
            Transaction.objects.create(
                **({"account": destination} if to_account else {"bank": destination}),
                paid_amount=amount,
                type="plus",
                description=description,
                user=request.user,
                transfer_ref=ref,
            )

            # balances updated automatically by post_save signal

        return Response({
            "message": "تم تحويل الأموال بنجاح",
            "amount": amount,
            "from": source.id,
            "to": destination.id,
            "source_type": "account" if from_account else "bank",
            "destination_type": "account" if to_account else "bank",
        })

class ClasseEffectifAPIView(APIView):
    def get(self, request, classe_id):
        try:
            classe = Classe.objects.get(id=classe_id)
        except Classe.DoesNotExist:
            return Response(
                {"error": "Classe introuvable"},
                status=status.HTTP_404_NOT_FOUND
            )

        nombre_inscrits = classe.etudiants.filter(
            etat='inscrit'
        ).count()

        return Response({
            "classe_id": classe.id,
            "classe": classe.nom,
            "niveau": classe.niveau,
            "totals": nombre_inscrits
        })

class CompetitionViewSet(viewsets.ModelViewSet):
    queryset = Competition.objects.all()
    serializer_class = CompetitionSerializer

    @action(detail=True, methods=['get'], url_path='statistics')
    def statistics(self, request, pk=None):

        competition = self.get_object()

        tasfiya_id = request.query_params.get('tasfiyaId')

        all_participants = Participant.objects.filter(
            competition=competition
        )

        # filter by tasfiya
        if tasfiya_id:
            all_participants = all_participants.filter(
                evaluations__tasfiya_id=tasfiya_id
            ).distinct()

        total_all = all_participants.count()

        present_all = all_participants.filter(
            evaluations__tasfiya_id=tasfiya_id if tasfiya_id else None
        ).distinct().count() if tasfiya_id else all_participants.filter(
            evaluations__isnull=False
        ).distinct().count()

        absent_all = total_all - present_all

        percent_all = 0
        if total_all > 0:
            percent_all = round((present_all / total_all) * 100, 1)

        levels = CompetitionLevel.objects.filter(
            competition=competition
        )

        levels_data = []

        for level in levels:

            participants = all_participants.filter(level=level)

            total = participants.count()

            if tasfiya_id:
                present = participants.filter(
                    evaluations__tasfiya_id=tasfiya_id
                ).distinct().count()
            else:
                present = participants.filter(
                    evaluations__isnull=False
                ).distinct().count()

            absent = total - present

            percent = 0
            if total > 0:
                percent = round((present / total) * 100, 1)

            levels_data.append({
                "level_id": level.id,
                "level_name": level.name,
                "total_participants": total,
                "present": present,
                "absent": absent,
                "percent": percent
            })

        return Response({
            "competition_id": competition.id,
            "competition_title": competition.title,
            "tasfiya_id": tasfiya_id,
            "total_participants": total_all,
            "total_present": present_all,
            "total_absent": absent_all,
            "percent_all": percent_all,
            "levels": levels_data
        })

class TasfiyaViewSet(viewsets.ModelViewSet):
    queryset = Tasfiya.objects.all()
    serializer_class = TasfiyaSerializer

class CompetitionLevelFilter(django_filters.FilterSet):
    competition = django_filters.NumberFilter(field_name='competition_id')

    class Meta:
        model = CompetitionLevel
        fields = ['competition']

class CompetitionLevelViewSet(viewsets.ModelViewSet):
    queryset = CompetitionLevel.objects.all()
    serializer_class = CompetitionLevelSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = CompetitionLevelFilter

class JugeViewSet(viewsets.ModelViewSet):
    queryset = Juge.objects.all()
    serializer_class = JugeSerializer

    @action(detail=False, methods=['post'], url_path='juges')
    def assign_juges(self, request):
        juges = request.data.get('juges', [])
        competition_id = request.data.get('competition')

        if not juges:
            return Response(
                {'error': 'يجب اختيار حكم واحد على الأقل'},
                status=400
            )

        created = []
        for juge_id in juges:
            
            obj, _ = Juge.objects.get_or_create(
                competition_id=competition_id,
                user_id=juge_id
            )
            created.append(obj)

        serializer = JugeSerializer(
            created,
            many=True
        )

        return Response(serializer.data, status=201)

    # 🔹 GET : récupérer juges d’un competition
    @action(detail=True, methods=['get'], url_path='juges')
    def get_juges(self, request, pk=None):
        competition_id = pk

        qs = Juge.objects.filter(competition_id=competition_id).select_related('user') 
        serializer = self.get_serializer(qs, many=True)

        return Response(serializer.data)

class ParticipantViewSet(viewsets.ModelViewSet):
    queryset = Participant.objects.all()
    serializer_class = ParticipantSerializer

class EvaluationViewSet(viewsets.ModelViewSet):
    queryset = Evaluation.objects.all()
    serializer_class = EvaluationSerializer
    permission_classes = [IsAuthenticated]

    def perform_create(self, serializer):
        user = self.request.user

        participant = serializer.validated_data.get('participant')
        competition_id = self.request.data.get('competition')  # récupère depuis le payload
        tasfiya = serializer.validated_data.get('tasfiya')

        if not participant:
            raise serializers.ValidationError({'participant': 'Ce champ est requis.'})
        if not competition_id:
            raise serializers.ValidationError({'competition': 'Ce champ est requis.'})

        # Vérifier que le participant appartient bien à cette compétition
        if participant.competition.id != int(competition_id):
            raise serializers.ValidationError(
                {"participant": "Le participant ne fait pas partie de cette compétition."}
            )

        # Vérifier que l'utilisateur est juge pour cette compétition
        try:
            juge = Juge.objects.get(
                competition_id=competition_id,
                user=user
            )
        except Juge.DoesNotExist:
            raise serializers.ValidationError(
                {"detail": "Vous n'êtes pas juge pour cette compétition."}
            )

        serializer.save(juge=juge)

    @action(detail=False, methods=['post'], url_path='excel')
    def excel_format(self, request):

        tasfiya_id = request.data.get("tasfiya_id")
        level = request.data.get("level")

        if not tasfiya_id or not level:
            return Response(
                {"detail": "tasfiya_id et level sont obligatoires."},
                status=400
            )

        # STEP 1: Get ALL participants for this level
        participants = (
            Participant.objects
            .filter(level_id=level)
            .select_related(
                'etudiant',
                'etudiant__classe'
            )
        )

        # STEP 2: Get evaluations (if exist)
        evaluations = (
            Evaluation.objects
            .filter(
                tasfiya_id=tasfiya_id,
                participant__level_id=level
            )
            .select_related(
                'juge',
                'participant'
            )
            .order_by('participant_id', 'juge_id')
        )

        # Group evaluations by participant
        eval_dict = {}
        for e in evaluations:
            eval_dict.setdefault(e.participant_id, []).append(e)

        result = []

        # STEP 3: Loop over ALL participants
        for p in participants:

            row = {
                "participant_id": p.id,
                "tasfiya": tasfiya_id,
                "etudiant": p.etudiant_id,
                "etudiant_name": p.etudiant.student_name,
                "class": (
                    p.etudiant.classe.nom
                    if p.etudiant.classe else None
                ),
                "total_score": 0,
                "totale_scores": 0,
            }

            participant_evals = eval_dict.get(p.id, [])

            # Add up to 3 judges
            for index, e in enumerate(participant_evals[:3], start=1):

                score = (
                    e.personality +
                    e.voice +
                    e.performance +
                    e.memorization
                )

                row[f"juge_{index}_id"] = e.juge.id if e.juge else None
                row[f"juge_{index}_personality"] = e.personality
                row[f"juge_{index}_voice"] = e.voice
                row[f"juge_{index}_performance"] = e.performance
                row[f"juge_{index}_memorization"] = e.memorization
                row[f"juge_{index}_score"] = score

            # ✅ Calculate average
            scores = [
                row.get(f"juge_{i}_score")
                for i in (1, 2, 3)
                if row.get(f"juge_{i}_score") is not None
            ]

            if scores:
                row["totale_scores"] = sum(scores)
                row["total_score"] = round(sum(scores) / len(scores), 2)

            result.append(row)

        # ✅ Sort by total_score DESC
        result.sort(key=lambda x: x["total_score"], reverse=True)

        return Response(result)
        
    def get_queryset(self):
        queryset = Evaluation.objects.all()

        participant = self.request.query_params.get('participant')
        tasfiya = self.request.query_params.get('tasfiya')

        if participant:
            queryset = queryset.filter(participant_id=participant)

        if tasfiya:
            queryset = queryset.filter(tasfiya_id=tasfiya)

        return queryset

# ─── Web Push helpers ────────────────────────────────────────────────────────

def _send_push(sub, payload: dict):
    """Send a single push notification. Called in a background thread."""
    try:
        from pywebpush import webpush, WebPushException
        webpush(
            subscription_info={
                'endpoint': sub.endpoint,
                'keys': {'p256dh': sub.p256dh, 'auth': sub.auth}
            },
            data=json.dumps(payload),
            vapid_private_key=settings.VAPID_PRIVATE_KEY,
            vapid_claims=settings.VAPID_CLAIMS,
        )
    except Exception as exc:
        # 410 Gone = subscription expired, remove it
        if hasattr(exc, 'response') and exc.response and exc.response.status_code == 410:
            sub.delete()


def send_push_to_agent(agent, payload: dict):
    """Fire push notifications to all of an agent's subscriptions (non-blocking)."""
    subscriptions = list(PushSubscription.objects.filter(agent=agent))
    for sub in subscriptions:
        threading.Thread(target=_send_push, args=(sub, payload), daemon=True).start()


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def push_subscribe(request):
    agent = getattr(request.user, 'agent_profile', None)
    if not agent:
        return Response({'detail': 'Not an agent.'}, status=403)
    data = request.data
    PushSubscription.objects.update_or_create(
        endpoint=data['endpoint'],
        defaults={'agent': agent, 'p256dh': data['p256dh'], 'auth': data['auth']}
    )
    return Response({'status': 'subscribed'})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def push_unsubscribe(request):
    endpoint = request.data.get('endpoint', '')
    PushSubscription.objects.filter(endpoint=endpoint).delete()
    return Response({'status': 'unsubscribed'})


class AgentPortalViewSet(viewsets.ViewSet):
    """Read-only portal for agents — sees only their own students."""
    permission_classes = [IsAuthenticated]

    def _get_agent(self, request):
        agent = getattr(request.user, 'agent_profile', None)
        if not agent:
            return None
        return agent

    @action(detail=False, methods=['get'], url_path='dashboard')
    def dashboard(self, request):
        agent = self._get_agent(request)
        if not agent:
            return Response({'detail': 'Not an agent account.'}, status=403)

        today = timezone.localdate()
        students = Etudiant.objects.filter(agent=agent, etat='inscrit') if hasattr(Etudiant, 'etat') else \
                   Etudiant.objects.filter(agent=agent, is_inscrire=1)

        student_ids = list(students.values_list('id', flat=True))

        absences_month = DailyAbsence.objects.filter(
            student_id__in=student_ids,
            date__year=today.year,
            date__month=today.month
        ).count()

        payments = Paiement.objects.filter(etudiant_id__in=student_ids)
        total_paid = payments.aggregate(s=Sum('paid_amount'))['s'] or 0
        total_remaining = payments.aggregate(s=Sum('remaining_amount'))['s'] or 0

        return Response({
            'student_count': students.count(),
            'absences_this_month': absences_month,
            'total_paid': float(total_paid),
            'total_remaining': float(total_remaining),
            'agent_name': agent.agent_name,
            'agent_phone': agent.phone,
        })

    @action(detail=False, methods=['get'], url_path='students')
    def students(self, request):
        agent = self._get_agent(request)
        if not agent:
            return Response({'detail': 'Not an agent account.'}, status=403)

        qs = Etudiant.objects.filter(agent=agent, is_inscrire=1).select_related(
            'classe', 'level', 'branche'
        ).order_by('student_name')

        search = request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(student_name__icontains=search)

        data = []
        for s in qs:
            data.append({
                'id': s.id,
                'student_name': s.student_name,
                'gender': s.gender,
                'classe': s.classe.nom if s.classe else '',
                'classe_id': s.classe.id if s.classe else None,
                'level': s.level.level_name if s.level else '',
                'branche': s.branche.nom if s.branche else '',
                'etat': s.etat,
                'suspension_reason': s.suspension_reason or '',
                'fees': float(s.fees),
                'remaining': float(s.remaining),
            })
        return Response(data)

    @action(detail=False, methods=['get'], url_path=r'students/(?P<student_id>\d+)')
    def student_detail(self, request, student_id=None):
        agent = self._get_agent(request)
        if not agent:
            return Response({'detail': 'Not an agent account.'}, status=403)

        try:
            student = Etudiant.objects.select_related('classe', 'level', 'branche', 'agent').get(
                id=student_id, agent=agent
            )
        except Etudiant.DoesNotExist:
            return Response({'detail': 'Not found.'}, status=404)

        # Get all academic years that have at least one payment for this student
        all_payments = Paiement.objects.filter(etudiant=student).select_related(
            'academic_year'
        ).order_by('academic_year__start_date', 'month')

        academic_years = {}
        for p in all_payments:
            ay = p.academic_year
            if ay and ay.id not in academic_years:
                academic_years[ay.id] = {'obj': ay, 'payments': {}}
            if ay:
                academic_years[ay.id]['payments'][p.month] = p

        reg_date = student.date_inscription
        suspend_date = (
            student.date_desectivation
            if hasattr(student, 'date_desectivation') and student.etat == 'suspendu'
            else None
        )
        # student.remaining = fees - discount = net monthly fee (same as /payment page's month_fee)
        month_fee = Decimal(str(student.remaining)) if student.remaining else Decimal('0')

        payment_years = []
        for ay_id, ay_data in sorted(academic_years.items(), key=lambda x: x[1]['obj'].start_date):
            ay = ay_data['obj']
            pay_dict = ay_data['payments']
            start_month = ay.start_date.month

            months_data = []
            for month in range(1, 13):
                p = pay_dict.get(month)
                # Determine calendar year for this month inside the academic year
                cal_year = ay.start_date.year if month >= start_month else ay.start_date.year + 1

                # After suspension → free
                if suspend_date:
                    if (cal_year > suspend_date.year) or \
                       (cal_year == suspend_date.year and month > suspend_date.month):
                        months_data.append({
                            'month': month,
                            'month_name_ar': ARABIC_MONTHS[month - 1],
                            'status': 'paid',
                            'due_amount': 0.0,
                            'paid_amount': 0.0,
                            'remaining_amount': 0.0,
                        })
                        continue

                if p:
                    # Actual payment record exists
                    status = 'paid' if p.remaining_amount == 0 else (
                        'partial' if p.paid_amount > 0 else 'unpaid'
                    )
                    months_data.append({
                        'month': month,
                        'calendar_year': cal_year,
                        'month_name_ar': ARABIC_MONTHS[month - 1],
                        'status': status,
                        'due_amount': float(p.due_amount),
                        'paid_amount': float(p.paid_amount),
                        'remaining_amount': float(p.remaining_amount),
                        'payment_date': str(p.payment_date) if p.payment_date else None,
                    })
                else:
                    # No payment record — determine if month is before registration (free)
                    if reg_date and (
                        cal_year < reg_date.year or
                        (cal_year == reg_date.year and month < reg_date.month)
                    ):
                        months_data.append({
                            'month': month,
                            'calendar_year': cal_year,
                            'month_name_ar': ARABIC_MONTHS[month - 1],
                            'status': 'paid',
                            'due_amount': 0.0,
                            'paid_amount': 0.0,
                            'remaining_amount': 0.0,
                        })
                    else:
                        months_data.append({
                            'month': month,
                            'calendar_year': cal_year,
                            'month_name_ar': ARABIC_MONTHS[month - 1],
                            'status': 'unpaid',
                            'due_amount': float(month_fee),
                            'paid_amount': 0.0,
                            'remaining_amount': float(month_fee),
                        })

            payment_years.append({
                'year_id': ay.id,
                'year': ay.year,
                'months': months_data,
            })

        absences = DailyAbsence.objects.filter(student=student).order_by('-date')[:50]

        # paid_total = all money actually received
        paid_total = float(all_payments.aggregate(s=Sum('paid_amount'))['s'] or 0)

        # debt = remaining on actual records (past unpaid/partial months)
        # + virtual months with no record whose calendar date has already passed
        today = date.today()
        debt = float(all_payments.aggregate(s=Sum('remaining_amount'))['s'] or 0)
        for ay_data in academic_years.values():
            ay = ay_data['obj']
            for month in range(1, 13):
                if month in ay_data['payments']:
                    continue  # already in debt via remaining_amount above
                cal_year = ay.start_date.year if month >= ay.start_date.month else ay.start_date.year + 1
                month_date = date(cal_year, month, 1)
                if month_date > today:
                    continue  # future month — not yet a debt
                # Check registration / suspension
                if reg_date and (
                    cal_year < reg_date.year or
                    (cal_year == reg_date.year and month < reg_date.month)
                ):
                    continue  # before registration — free
                if suspend_date and (
                    cal_year > suspend_date.year or
                    (cal_year == suspend_date.year and month > suspend_date.month)
                ):
                    continue  # after suspension — free
                debt += float(month_fee)
        remaining_total = debt

        return Response({
            'id': student.id,
            'student_name': student.student_name,
            'gender': student.gender,
            'birth_date': str(student.birth_date) if student.birth_date else None,
            'classe': student.classe.nom if student.classe else '',
            'level': student.level.level_name if student.level else '',
            'branche': student.branche.nom if student.branche else '',
            'fees': float(student.fees),
            'discount': float(student.discount),
            'remaining': float(student.remaining),
            'payment_nature': student.payment_nature,
            'date_inscription': str(student.date_inscription),
            'payment_years': payment_years,
            'paid_total': paid_total,
            'remaining_total': remaining_total,
            'absences': [
                {
                    'id': a.id,
                    'date': str(a.date),
                    'session': a.session,
                    'justified': a.justified_absence,
                    'remark': a.remark or '',
                }
                for a in absences
            ],
        })

    @action(detail=False, methods=['get'], url_path='profile')
    def profile(self, request):
        agent = self._get_agent(request)
        if not agent:
            return Response({'detail': 'Not an agent account.'}, status=403)

        return Response({
            'id': agent.id,
            'agent_name': agent.agent_name,
            'phone': agent.phone,
            'phone_2': agent.phone_2,
            'whatsapp_phone': agent.whatsapp_phone,
            'profession': agent.profession,
            'user_first_name': request.user.first_name or '',
            'active_students': active_agent_students(agent).count(),
        })

    @action(detail=False, methods=['get'], url_path='notifications')
    def notifications(self, request):
        agent = self._get_agent(request)
        if not agent:
            return Response({'detail': 'Not an agent account.'}, status=403)

        since = timezone.localdate() - timezone.timedelta(days=30)
        students = Etudiant.objects.filter(agent=agent, is_inscrire=1).select_related('classe', 'level')
        student_ids = [s.id for s in students]
        student_map = {s.id: s for s in students}

        # Absences last 30 days
        absences = (
            DailyAbsence.objects
            .filter(student_id__in=student_ids, date__gte=since)
            .select_related('student')
            .order_by('-date', '-id')[:30]
        )

        data = []
        for a in absences:
            data.append({
                'type': 'absence',
                'id': a.id,
                'student_name': a.student.student_name,
                'gender': a.student.gender,
                'date': a.date.strftime('%Y-%m-%d'),
                'session': a.session,
                'justified': a.justified_absence,
                'remark': a.remark or '',
                'agent_response': a.agent_response or '',
            })

        # Suspended students (suspended in last 30 days)
        suspended = [
            s for s in students
            if s.etat == 'suspendu'
            and s.date_desectivation
            and s.date_desectivation >= since
        ]
        for s in suspended:
            data.append({
                'type': 'suspension',
                'id': f'susp-{s.id}',
                'student_name': s.student_name,
                'gender': s.gender,
                'date': s.date_desectivation.strftime('%Y-%m-%d'),
                'session': '',
                'justified': False,
                'remark': s.suspension_reason or '',
            })

        # Sort all by date desc
        data.sort(key=lambda x: x['date'], reverse=True)
        return Response(data)

    @action(detail=False, methods=['patch'], url_path=r'absence-respond/(?P<absence_id>\d+)')
    def absence_respond(self, request, absence_id=None):
        agent = self._get_agent(request)
        if not agent:
            return Response({'detail': 'Not an agent account.'}, status=403)

        try:
            absence = DailyAbsence.objects.select_related('student__agent').get(pk=absence_id)
        except DailyAbsence.DoesNotExist:
            return Response({'detail': 'Not found.'}, status=404)

        if absence.student.agent_id != agent.id:
            return Response({'detail': 'Forbidden.'}, status=403)

        response_text = request.data.get('agent_response', '').strip()
        absence.agent_response = response_text
        absence.save(update_fields=['agent_response'])

        return Response({'id': absence.id, 'agent_response': absence.agent_response})


class AttestationViewSet(viewsets.ModelViewSet):
    queryset = Attestation.objects.all()
    serializer_class = AttestationSerializer

    def perform_create(self, serializer):
        attestation = serializer.save()

        if str(self.request.data.get('level', '')) != '60':
            return

        etudiant = attestation.etudiant
        if not etudiant:
            return

        gender_map = {'M': 'ذكور', 'F': 'إناث'}
        gender = gender_map.get(etudiant.gender, 'ذكور')

        type_ijaza = self.request.data.get('type_ijaza', 'حافظ')
        type_certified = self.request.data.get('type_certified', 'حفص')

        EtudiantCertified.objects.create(
            full_name=etudiant.student_name or '',
            NNI=etudiant.nni or '',
            phone=etudiant.phone or '',
            date=attestation.date_emission,
            birth_date=etudiant.birth_date or attestation.date_emission,
            birth_city=etudiant.birth_place or '',
            photo=etudiant.student_photo or None,
            year=attestation.date_emission.year,
            type_ijaza=type_ijaza,
            type=type_certified,
            gender=gender,
        )

class EvaluationMonthResultViewSet(viewsets.ModelViewSet):
    queryset = EvaluationMonthResult.objects.select_related('student', 'period').all()
    serializer_class = EvaluationMonthResultSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        classe_id = self.request.query_params.get('classe')
        period_id = self.request.query_params.get('period')
        student_id = self.request.query_params.get('student')
        if classe_id:
            qs = qs.filter(student__classe_id=classe_id)
        if period_id:
            qs = qs.filter(period_id=period_id)
        if student_id:
            qs = qs.filter(student_id=student_id)
        return qs

    @action(detail=False, methods=['get'], url_path='bulk-get')
    def bulk_get(self, request):
        classe_id = request.query_params.get('classe')
        period_id = request.query_params.get('period')

        archived_qs = EvaluationMonthResult.objects.filter(
            archived_in_class_q(classe_id), period_id=period_id, is_archived=True)
        is_archived = archived_qs.exists()

        if is_archived:
            # frozen list: students archived in this class, even if moved since
            qs = archived_qs
        else:
            # live list; periods archived in another class stay in that class's archive
            qs = EvaluationMonthResult.objects.filter(
                student__classe_id=classe_id, period_id=period_id).exclude(is_archived=True)
        qs = qs.select_related('student', 'student__classe', 'student__branche')

        data = []
        for r in qs:
            data.append({
                'id': r.id,
                'student': r.student_id,
                'student_name': r.student.student_name,
                'student_etat': r.student.etat,
                'period': r.period_id,
                'louh': r.louh,
                'ahzab': r.ahzab,
                'adaa': r.adaa,
                'taqdir': r.taqdir,
                'notes': r.notes,
                'is_archived': r.is_archived,
            })
            if is_archived:
                mark_moved(data[-1], r.student, classe_id)
        return Response({'reports': data, 'is_archived': is_archived})

    @action(detail=False, methods=['post'], url_path='bulk-archive')
    def bulk_archive(self, request):
        classe_id = request.data.get('classe')
        period_id = request.data.get('period')
        updated = EvaluationMonthResult.objects.filter(
            student__classe_id=classe_id, period_id=period_id, is_archived=False,
        ).exclude(
            louh='', ahzab='', adaa='', taqdir='',
        ).update(is_archived=True, **archive_snapshot(classe_id))
        return Response({'archived': updated})

    @action(detail=False, methods=['post'], url_path='bulk-unarchive')
    def bulk_unarchive(self, request):
        classe_id = request.data.get('classe')
        period_id = request.data.get('period')
        updated = EvaluationMonthResult.objects.filter(
            archived_in_class_q(classe_id), period_id=period_id, is_archived=True,
        ).update(is_archived=False)
        return Response({'unarchived': updated})

    @action(detail=False, methods=['post'], url_path='bulk-save')
    def bulk_save(self, request):
        reports = request.data if isinstance(request.data, list) else request.data.get('results', [])
        created = 0
        updated = 0
        # archived results are frozen: never overwritten (e.g. from a student's new class)
        frozen = set(EvaluationMonthResult.objects.filter(
            is_archived=True,
            student_id__in=[d.get('student') for d in reports],
        ).values_list('student_id', 'period_id'))
        for data in reports:
            if (int(data['student']), int(data['period'])) in frozen:
                continue
            obj, is_created = EvaluationMonthResult.objects.update_or_create(
                student_id=data['student'],
                period_id=data['period'],
                defaults={
                    'louh':   data.get('louh', ''),
                    'ahzab':  data.get('ahzab', ''),
                    'adaa':   data.get('adaa', ''),
                    'taqdir': data.get('taqdir', ''),
                    'notes':  data.get('notes', ''),
                    'user':   request.user,
                }
            )
            if is_created:
                created += 1
            else:
                updated += 1
        return Response({'created': created, 'updated': updated})


class ExitCertificateViewSet(viewsets.ModelViewSet):
    queryset = ExitCertificate.objects.select_related(
        'student', 'student__classe', 'student__branche', 'student__level'
    ).all()
    serializer_class = ExitCertificateSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        student_id = self.request.query_params.get('student')
        if student_id:
            qs = qs.filter(student_id=student_id)
        return qs


@api_view(['GET'])
def attestation_certified_stats(request):
    from django.db.models import Count

    attestation_by_type = (
        Attestation.objects
        .values('type')
        .annotate(count=Count('id'))
        .order_by('type')
    )

    certified_by_type_ijaza = (
        EtudiantCertified.objects
        .values('type_ijaza')
        .annotate(count=Count('id'))
        .order_by('type_ijaza')
    )

    certified_by_type = (
        EtudiantCertified.objects
        .values('type')
        .annotate(count=Count('id'))
        .order_by('type')
    )

    certified_by_gender = (
        EtudiantCertified.objects
        .values('gender')
        .annotate(count=Count('id'))
        .order_by('gender')
    )

    return Response({
        'attestation_by_type':      list(attestation_by_type),
        'certified_by_type_ijaza':  list(certified_by_type_ijaza),
        'certified_by_type':        list(certified_by_type),
        'certified_by_gender':      list(certified_by_gender),
        'total_attestations':       Attestation.objects.count(),
        'total_certified':          EtudiantCertified.objects.count(),
    })

@api_view(['GET'])
def daily_absence_list(request):
    queryset = DailyAbsence.objects.all()
    month = request.query_params.get('month')  # ex: '07'
    year = request.query_params.get('year')    # ex: '2024-2025'

    if month and year:
        try:
            month_int = int(month.lstrip('0'))  # '07' => 7
            queryset = queryset.filter(
                date__month=month_int,
                currentYear__iexact=year.strip()  # ignore espaces
            )
        except ValueError:
            return Response({"error": "Invalid month format"}, status=400)

    serializer = DailyAbsenceSerializer(queryset, many=True)
    return Response(serializer.data)


def _same_month_proportion(reg_day, suspend_day, days_in_month):
    """
    Registration and suspension (or cut-off date) in the same month.
    Cut-off on the last day of the month = the whole registration month, charged with
    the usual inscription rule (day 1-5 -> full month). Before that: the days between,
    as before (unchanged for real mid-month suspensions).
    """
    if suspend_day >= days_in_month:
        return _inscription_month_proportion(reg_day, days_in_month)
    return Decimal(max(suspend_day - reg_day, 0)) / Decimal(days_in_month)


def _inscription_month_proportion(reg_day, days_in_month):
    """
    day  1– 5 → full month (1)
    day  6–24 → (days_in_month - day + 1) / days_in_month
    day 25    → 5 / days_in_month
    day 26+   → 0 (skip inscription month entirely)
    """
    if reg_day <= 5:
        return Decimal("1")
    elif reg_day <= 24:
        return Decimal(days_in_month - reg_day + 1) / Decimal(days_in_month)
    elif reg_day == 25:
        return Decimal(5) / Decimal(days_in_month)
    else:
        return Decimal("0")


@api_view(['GET'])
def student_payments(request):
    student_id = request.GET.get('student_id')
    year_id = request.GET.get('academic_year')
    full_month_fee = request.GET.get('month_fee')

    # Vérifier le montant mensuel
    try:
        full_month_fee = Decimal(full_month_fee)
    except:
        return Response({"error": "Invalid month_fee"}, status=400)

    # Récupérer l'étudiant et l'année académique
    try:
        student = Etudiant.objects.get(id=student_id)
        academic_year = AcademicYear.objects.get(id=year_id)
    except:
        return Response({"error": "Invalid student or academic year"}, status=400)

    return Response(compute_student_months(student, academic_year, full_month_fee))


def split_payment_by_month_balance(student, payments):
    """Re-split the total paid between the given months (in the order sent), each month
    receiving at most its current balance. Returns new payment dicts."""
    if not payments:
        return payments
    balances = {}
    for year_id in {p.get("academic_year") for p in payments}:
        ay = AcademicYear.objects.filter(pk=year_id).first()
        if not ay:
            continue
        for row in compute_student_months(student, ay, student.remaining):
            balances[(year_id, row["month"])] = Decimal(str(row["remaining_amount"]))

    left = sum(Decimal(str(p.get("paid_amount") or 0)) for p in payments)
    out = []
    for p in payments:
        key = (p.get("academic_year"), p.get("month"))
        due = balances.get(key, Decimal(str(p.get("due_amount") or 0)))
        paid = min(due, left) if left > 0 else Decimal("0")
        left -= paid
        out.append({**p, "due_amount": due, "paid_amount": paid, "remaining_amount": due - paid})
    # anything paid beyond the balances stays on the last month (never lose money)
    if left > 0 and out:
        out[-1]["paid_amount"] += left
        out[-1]["remaining_amount"] = max(Decimal("0"), out[-1]["due_amount"] - out[-1]["paid_amount"])
    return out


def compute_student_months(student, academic_year, full_month_fee):
    """Per-month due / paid / remaining of a student for an academic year
    (prorated registration month, suspension month, stored payments).
    Used by the payment page and to split a payment between months server-side."""
    full_month_fee = Decimal(str(full_month_fee or 0))

    # Paiements existants
    payments = Paiement.objects.filter(
        etudiant=student,
        academic_year=academic_year
    ).values('month', 'paid_amount', 'remaining_amount')
    payments_dict = {p['month']: p for p in payments}

    registration_date = student.date_inscription
    registration_year = registration_date.year
    start_month = academic_year.start_date.month

    # Suspension info
    suspend_date = student.date_desectivation if student.etat == 'suspendu' and student.date_desectivation else None

    result = []

    # Academic year order: start_month first (e.g. 10,11,12,1,2,...,9)
    month_order = list(range(start_month, 13)) + list(range(1, start_month))

    for month in month_order:
        payment = payments_dict.get(month)

        # Compute the actual calendar year for this month within the academic year.
        # Months >= start_month fall in the start year; others fall in start_year + 1.
        calendar_year = academic_year.start_date.year if month >= start_month else academic_year.start_date.year + 1

        # Months strictly after suspension → not due
        if suspend_date:
            if (calendar_year > suspend_date.year) or \
               (calendar_year == suspend_date.year and month > suspend_date.month):
                due_amount = paid_amount = remaining_amount = Decimal("0.00")
                status, status_bool = "paid", True
                result.append({
                    "month": month,
                    "month_name_ar": ARABIC_MONTHS[month - 1],
                    "status": status,
                    "status_bool": status_bool,
                    "due_amount": float(due_amount),
                    "paid_amount": float(paid_amount),
                    "remaining_amount": float(remaining_amount)
                })
                continue

        # ---------------------------
        # Mois avant inscription
        # ---------------------------
        if calendar_year < registration_year:
            if payment:
                remaining_amount = Decimal(payment['remaining_amount'])
                due_amount = Decimal(payment['paid_amount']) + remaining_amount
                paid_amount = Decimal(payment['paid_amount'])
                status, status_bool = ("unpaid", False) if remaining_amount > 0 else ("paid", True)
            else:
                due_amount = paid_amount = remaining_amount = Decimal("0.00")
                status, status_bool = "paid", True

        # ---------------------------
        # Mois de l'année d'inscription
        # ---------------------------
        elif calendar_year == registration_year:
            if month < registration_date.month:
                # A Paiement record may exist here for a reactivated student's suspension month
                if payment:
                    remaining_amount = Decimal(payment['remaining_amount'])
                    paid_amount      = Decimal(payment['paid_amount'])
                    due_amount       = paid_amount + remaining_amount
                    if remaining_amount > 0:
                        status, status_bool = ("partial" if paid_amount > 0 else "unpaid"), False
                    else:
                        status, status_bool = "paid", True
                else:
                    due_amount = paid_amount = remaining_amount = Decimal("0.00")
                    status, status_bool = "paid", True
            elif month == registration_date.month:
                if payment:
                    # Use stored amounts — may have been frozen at a different fee
                    paid_amount = Decimal(payment['paid_amount'])
                    remaining_amount = Decimal(payment['remaining_amount']) if payment.get('remaining_amount') is not None else Decimal('0')
                    due_amount = paid_amount + remaining_amount
                else:
                    days_in_month = monthrange(calendar_year, month)[1]
                    proportion = _inscription_month_proportion(registration_date.day, days_in_month)
                    due_amount = (full_month_fee * proportion).quantize(Decimal("0.01"))
                    paid_amount = Decimal("0.00")
                    remaining_amount = due_amount

                if remaining_amount <= 0:
                    status, status_bool = "paid", True
                elif paid_amount > 0:
                    status, status_bool = "partial", False
                else:
                    status, status_bool = "unpaid", False
            else:
                if payment:
                    paid_amount = Decimal(payment['paid_amount'])
                    remaining_amount = Decimal(payment['remaining_amount']) if payment.get('remaining_amount') is not None else Decimal('0')
                    due_amount = paid_amount + remaining_amount
                else:
                    due_amount = full_month_fee
                    paid_amount = Decimal("0.00")
                    remaining_amount = due_amount

                if remaining_amount <= 0:
                    status, status_bool = "paid", True
                elif paid_amount > 0:
                    status, status_bool = "partial", False
                else:
                    status, status_bool = "unpaid", False

        # ---------------------------
        # Mois après l'année d'inscription
        # ---------------------------
        else:
            if payment:
                paid_amount = Decimal(payment['paid_amount'])
                remaining_amount = Decimal(payment['remaining_amount']) if payment.get('remaining_amount') is not None else Decimal('0')
                due_amount = paid_amount + remaining_amount
            else:
                due_amount = full_month_fee
                paid_amount = Decimal("0.00")
                remaining_amount = due_amount

            if remaining_amount <= 0:
                status, status_bool = "paid", True
            elif paid_amount > 0:
                status, status_bool = "partial", False
            else:
                status, status_bool = "unpaid", False

        # Override due_amount for suspension month (prorated) — mirrors unpaid_months_until_suspend
        if suspend_date and calendar_year == suspend_date.year and month == suspend_date.month:
            days_in_month = monthrange(calendar_year, month)[1]
            if calendar_year == registration_year and month == registration_date.month:
                # Inscription and suspension in the same month
                proportion = _same_month_proportion(registration_date.day, suspend_date.day, days_in_month)
            else:
                proportion = Decimal(suspend_date.day) / Decimal(days_in_month)
            due_amount = (full_month_fee * proportion).quantize(Decimal("0.01"))
            remaining_amount = max(due_amount - paid_amount, Decimal("0.00"))
            if remaining_amount <= 0:
                status, status_bool = "paid", True
            elif paid_amount > 0:
                status, status_bool = "partial", False
            else:
                status, status_bool = "unpaid", False

        result.append({
            "month": month,
            "month_name_ar": ARABIC_MONTHS[month - 1],
            "status": status,
            "status_bool": status_bool,
            "due_amount": float(due_amount),
            "paid_amount": float(paid_amount),
            "remaining_amount": float(remaining_amount)
        })

    return result


@api_view(['GET'])
def student_by_level(request):
    level_id = request.GET.get('level')

    if not level_id:
        return Response({"error": "Level is required"}, status=400)

    reports_qs = MonthlyReport.objects.filter(ahzab__isnull=False).exclude(ahzab='').order_by('-created_at')

    students = (
        Etudiant.objects
        .filter(level_id=level_id, is_inscrire=1, etat='inscrit')
        .select_related('level', 'agent')
        .prefetch_related(Prefetch('monthlyreport_set', queryset=reports_qs, to_attr='_prefetched_reports'))
        .only('id', 'student_name', 'part_count', 'fees', 'date_count', 'level_id', 'agent_id')
    )

    serializer = EtudiantLightSerializer(students, many=True)
    return Response(serializer.data)


@api_view(['GET'])
def participants_by_competition(request):
    competition_id = request.GET.get('competition')

    if not competition_id:
        return Response({"error": "competition is required"}, status=400)

    participants = Participant.objects.filter(
        competition_id=competition_id
    )

    serializer = ParticipantSerializer(participants, many=True)
    return Response(serializer.data)


@api_view(['GET'])
def tasfiyats_by_competition(request):
    competition_id = request.GET.get('competition')

    if not competition_id:
        return Response({"error": "competition is required"}, status=400)

    tasfiyats = Tasfiya.objects.filter(
        competition_id=competition_id
    )

    serializer = TasfiyaSerializer(tasfiyats, many=True)
    return Response(serializer.data)


@api_view(['GET'])
def participants_autocomplete(request):
    competition_id = request.GET.get('competition')
    search = request.GET.get('search', '').strip()

    if not competition_id:
        return Response([], status=200)

    queryset = Participant.objects.filter(
        competition_id=competition_id,
    ).select_related('etudiant', 'etudiant__agent')

    if search:
        queryset = queryset.filter(
            Q(etudiant__student_name__icontains=search) |
            Q(etudiant__id__icontains=search) |
            Q(etudiant__phone__icontains=search) |
            Q(etudiant__agent__agent_name__icontains=search) |
            Q(etudiant__agent__phone__icontains=search) |
            Q(etudiant__agent__phone_2__icontains=search) |
            Q(etudiant__agent__whatsapp_phone__icontains=search)
        )

    queryset = queryset[:10]  # limit for autocomplete

    serializer = ParticipantAutoSerializer(queryset, many=True)
    return Response(serializer.data)


@api_view(['GET'])
def participants_list(request):
    competition_id = request.GET.get('competition')
    level_id = request.GET.get('level')

    if not competition_id:
        return Response([], status=200)

    queryset = Participant.objects.filter(
        competition_id=competition_id,
        level_id=level_id,
    ).select_related('etudiant', 'etudiant__agent')

    serializer = ParticipantAutoSerializer(queryset, many=True)
    return Response(serializer.data)


@api_view(['POST'])
def assign_participants(request):

    competition_id = request.data.get('competition')
    participants = request.data.get('participants', [])

    if not competition_id:
        return Response(
            {"error": "Competition is required"},
            status=status.HTTP_400_BAD_REQUEST
        )

    if not participants:
        return Response(
            {"error": "No participants provided"},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        competition = Competition.objects.get(id=competition_id)
    except Competition.DoesNotExist:
        return Response(
            {"error": "Competition not found"},
            status=status.HTTP_404_NOT_FOUND
        )

    created = []
    skipped = []

    with transaction.atomic():
        for item in participants:
            etudiant_id = item.get('etudiant_id')
            level = item.get('level')

            if not etudiant_id or not level:
                continue

            obj, created_flag = Participant.objects.update_or_create(
                competition=competition,
                etudiant_id=etudiant_id,
                defaults={
                    "level_id": level
                }
            )

            if created_flag:
                created.append(etudiant_id)
            else:
                skipped.append(etudiant_id)

    return Response({
        "created": created,
        "skipped": skipped,
        "message": "Participants processed successfully"
    })


# @api_view(['GET'])
# def unpaid_months_until_suspend(request):
#     student_id = request.GET.get('student_id')
#     suspend_date = request.GET.get('suspend_date')
#     full_month_fee = request.GET.get('month_fee')

#     try:
#         suspend_date = date.fromisoformat(suspend_date)
#         full_month_fee = Decimal(full_month_fee)
#     except:
#         return Response({"error": "Invalid suspend_date or month_fee"}, status=400)

#     try:
#         student = Etudiant.objects.get(id=student_id)
#     except:
#         return Response({"error": "Student not found"}, status=404)

#     if suspend_date <= student.date_inscription:
#         return Response({"error": "Suspend before inscription"}, status=400)

#     ARABIC_MONTHS = [
#         'يناير','فبراير','مارس','أبريل','مايو','يونيو',
#         'يوليو','أغسطس','سبتمبر','أكتوبر','نوفمبر','ديسمبر'
#     ]

#     unpaid = []

#     academic_years = AcademicYear.objects.filter(
#         start_date__lte=suspend_date,
#         end_date__gte=student.date_inscription
#     ).order_by('start_date')

#     for academic_year in academic_years:

#         payments = Paiement.objects.filter(
#             etudiant=student,
#             academic_year=academic_year
#         ).values('month', 'paid_amount')

#         payments_dict = {
#             p['month']: Decimal(p['paid_amount']) for p in payments
#         }

#         year_start = academic_year.start_date
#         year_end = academic_year.end_date

#         current_date = max(student.date_inscription, year_start)
#         last_date = min(suspend_date, year_end)

#         # نبدأ من أول شهر فعلي
#         cursor = date(current_date.year, current_date.month, 1)

#         while cursor <= last_date.replace(day=1):

#             month = cursor.month
#             year = cursor.year
#             days_in_month = monthrange(year, month)[1]

#             # -----------------------
#             # حساب المبلغ المستحق
#             # -----------------------

#             # شهر التسجيل
#             if cursor.year == student.date_inscription.year and cursor.month == student.date_inscription.month:
#                 days_present = days_in_month - student.date_inscription.day + 1
#                 proportion = Decimal(days_present) / Decimal(days_in_month)
#                 due_amount = (full_month_fee * proportion).quantize(Decimal("0.01"))

#             # شهر الإيقاف
#             elif cursor.year == suspend_date.year and cursor.month == suspend_date.month:
#                 days_present = suspend_date.day - 1
#                 proportion = Decimal(days_present) / Decimal(days_in_month)
#                 due_amount = (full_month_fee * proportion).quantize(Decimal("0.01"))

#             # شهر عادي
#             else:
#                 due_amount = full_month_fee

#             paid_amount = payments_dict.get(month, Decimal("0.00"))
#             remaining = due_amount - paid_amount

#             if remaining > 0:
#                 unpaid.append({
#                     "academic_year": academic_year.year,
#                     "month": month,
#                     "month_name_ar": ARABIC_MONTHS[month - 1],
#                     "due_amount": float(due_amount),
#                     "paid_amount": float(paid_amount),
#                     "remaining_amount": float(remaining)
#                 })

#             # الشهر التالي
#             if month == 12:
#                 cursor = date(year + 1, 1, 1)
#             else:
#                 cursor = date(year, month + 1, 1)

#     return Response({
#         "student_id": student.id,
#         "suspend_date": suspend_date,
#         "total_unpaid": float(sum(u["remaining_amount"] for u in unpaid)),
#         "unpaid_months": unpaid
#     })

@api_view(['GET'])
def unpaid_months_until_suspend(request):
    student_id = request.GET.get('student_id')
    suspend_date_str = request.GET.get('suspend_date')
    full_month_fee = request.GET.get('month_fee')

    try:
        suspend_date = date.fromisoformat(suspend_date_str)
        full_month_fee = Decimal(full_month_fee)
    except:
        return Response({"error": "Invalid suspend_date or month_fee"}, status=400)

    try:
        student = Etudiant.objects.get(id=student_id)
    except:
        return Response({"error": "Student not found"}, status=404)

    if suspend_date < student.date_inscription:
        return Response({"error": "Suspend before inscription"}, status=400)

    if suspend_date == student.date_inscription:
        return Response({
            "student_id": student.id,
            "suspend_date": suspend_date_str,
            "total_unpaid": 0.0,
            "unpaid_months": []
        })

    ARABIC_MONTHS = [
        'يناير','فبراير','مارس','أبريل','مايو','يونيو',
        'يوليو','أغسطس','سبتمبر','أكتوبر','نوفمبر','ديسمبر'
    ]

    registration_date = student.date_inscription
    registration_year = registration_date.year

    unpaid = []

    academic_years = AcademicYear.objects.filter(
        start_date__lte=suspend_date,
        end_date__gte=registration_date
    ).order_by('start_date')

    for academic_year in academic_years:
        year_selected = int(academic_year.name)

        # Same payment fetch as student_payments — includes remaining_amount from DB
        payments = Paiement.objects.filter(
            etudiant=student,
            academic_year=academic_year
        ).values('month', 'paid_amount', 'remaining_amount')
        payments_dict = {p['month']: p for p in payments}

        # Theoretical end of academic year based on start_month (e.g. Oct→Sep of next year)
        ay_sm = academic_year.start_date.month
        if ay_sm > 1:
            ay_theo_end_m = ay_sm - 1
            ay_theo_end_y = academic_year.start_date.year + 1
        else:
            ay_theo_end_m = 12
            ay_theo_end_y = academic_year.start_date.year
        ay_theo_end = date(ay_theo_end_y, ay_theo_end_m,
                           monthrange(ay_theo_end_y, ay_theo_end_m)[1])

        # Month window for this academic year — cap by theoretical end to prevent wrong-year attribution
        period_start = max(registration_date, academic_year.start_date)
        period_end   = min(suspend_date, academic_year.end_date, ay_theo_end)

        cursor = date(period_start.year, period_start.month, 1)

        while cursor <= period_end.replace(day=1):
            month = cursor.month
            year  = cursor.year
            payment = payments_dict.get(month)

            # ── Due amount (mirrors student_payments logic) ──────────────
            is_suspend_month      = (year == suspend_date.year and month == suspend_date.month)
            is_registration_month = (year == registration_date.year and month == registration_date.month)
            days_in_month = monthrange(year, month)[1]

            if year < registration_year:
                # Calendar month before inscription year
                if payment:
                    remaining_amount = Decimal(payment['remaining_amount'])
                    due_amount  = Decimal(payment['paid_amount']) + remaining_amount
                    paid_amount = Decimal(payment['paid_amount'])
                else:
                    due_amount = paid_amount = remaining_amount = Decimal("0.00")

            elif year == registration_year:
                if month < registration_date.month:
                    due_amount = paid_amount = remaining_amount = Decimal("0.00")
                elif is_registration_month and is_suspend_month:
                    # Inscription and suspension in the same month → pay only the days between
                    proportion = _same_month_proportion(registration_date.day, suspend_date.day, days_in_month)
                    due_amount = (full_month_fee * proportion).quantize(Decimal("0.01"))
                    if payment:
                        paid_amount      = Decimal(payment['paid_amount'])
                        remaining_amount = due_amount - paid_amount
                    else:
                        paid_amount      = Decimal("0.00")
                        remaining_amount = due_amount
                elif is_registration_month:
                    proportion = _inscription_month_proportion(registration_date.day, days_in_month)
                    due_amount = (full_month_fee * proportion).quantize(Decimal("0.01"))
                    if payment:
                        paid_amount      = Decimal(payment['paid_amount'])
                        remaining_amount = due_amount - paid_amount
                    else:
                        paid_amount      = Decimal("0.00")
                        remaining_amount = due_amount
                elif is_suspend_month:
                    # Partial suspend month → pay only up to the suspend day
                    proportion = Decimal(suspend_date.day) / Decimal(days_in_month)
                    due_amount = (full_month_fee * proportion).quantize(Decimal("0.01"))
                    if payment:
                        paid_amount      = Decimal(payment['paid_amount'])
                        remaining_amount = due_amount - paid_amount
                    else:
                        paid_amount      = Decimal("0.00")
                        remaining_amount = due_amount
                else:
                    due_amount = full_month_fee
                    if payment:
                        paid_amount      = Decimal(payment['paid_amount'])
                        remaining_amount = Decimal(payment['remaining_amount']) if payment.get('remaining_amount') is not None else due_amount - paid_amount
                    else:
                        paid_amount      = Decimal("0.00")
                        remaining_amount = due_amount

            else:
                if is_suspend_month:
                    # Partial suspend month → pay only up to the suspend day
                    proportion = Decimal(suspend_date.day) / Decimal(days_in_month)
                    due_amount = (full_month_fee * proportion).quantize(Decimal("0.01"))
                else:
                    due_amount = full_month_fee
                if payment:
                    paid_amount      = Decimal(payment['paid_amount'])
                    remaining_amount = Decimal(payment['remaining_amount']) if payment.get('remaining_amount') is not None else due_amount - paid_amount
                else:
                    paid_amount      = Decimal("0.00")
                    remaining_amount = due_amount

            # ── Only include months with an outstanding balance ──────────
            if remaining_amount > 0:
                unpaid.append({
                    "academic_year": academic_year.year,
                    "month": month,
                    "month_name_ar": ARABIC_MONTHS[month - 1],
                    "due_amount":       float(due_amount),
                    "paid_amount":      float(paid_amount),
                    "remaining_amount": float(remaining_amount),
                    "status": "partial" if paid_amount > 0 else "unpaid",
                })

            # Next month
            cursor = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)

    total_unpaid = sum(u["remaining_amount"] for u in unpaid)

    return Response({
        "student_id": student.id,
        "suspend_date": suspend_date_str,
        "total_unpaid": float(total_unpaid),
        "unpaid_months": unpaid
    })


@api_view(['GET'])
def garant_payments(request):
    garant_id = request.GET.get('garant_id')
    year_id = request.GET.get('academic_year')
    full_month_fee = request.GET.get('month_fee')

    # Convert month_fee to Decimal
    try:
        full_month_fee = Decimal(full_month_fee) if full_month_fee else Decimal("0")
    except:
        return Response({"error": "Invalid month_fee value"}, status=400)

    # Arabic month names
    arabic_months = [
        'يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو',
        'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر'
    ]

    # Validate garant + year
    try:
        garant = Garant.objects.get(id=garant_id)
        academic_year = AcademicYear.objects.get(id=year_id)
    except (Etudiant.DoesNotExist, AcademicYear.DoesNotExist):
        return Response({"error": "Invalid garant or academic year"}, status=400)


    # Get all recorded payments
    payments = GarantPaiement.objects.filter(
        garant=garant,
        academic_year=academic_year
    ).values('month', 'due_amount', 'paid_amount', 'remaining_amount')

    payments_dict = {p['month']: p for p in payments}

    start_month = academic_year.start_date.month
    month_order = list(range(start_month, 13)) + list(range(1, start_month))

    result = []
    for month in month_order:

        # Normal month
        due_amount = full_month_fee
        payment = payments_dict.get(month)
        if payment:
            paid_amount = payment['paid_amount']
            remaining_amount = due_amount - paid_amount

            if remaining_amount <= 0:
                status, status_bool = "paid", True
            elif paid_amount > 0:
                status, status_bool = "partial", False
            else:
                status, status_bool = "unpaid", False
        else:
            paid_amount = Decimal("0.00")
            remaining_amount = due_amount
            status, status_bool = "unpaid", False

        result.append({
            "month": month,
            "month_name_ar": arabic_months[month - 1],
            "status": status,
            "status_bool": status_bool,
            "due_amount": float(due_amount),       # convert to float for JSON
            "paid_amount": float(paid_amount),
            "remaining_amount": float(remaining_amount)
        })

    return Response(result)


# On sauvegarde l'ancien état avant la mise à jour
@receiver(pre_save, sender=Transaction)
def store_old_values(sender, instance, **kwargs):

    # Skip signal si demandé
    if getattr(instance, "_skip_signal", False):
        return

    if instance.pk:
        try:
            old_instance = Transaction.objects.get(pk=instance.pk)
            instance._old_paid_amount = old_instance.paid_amount
            instance._old_type = old_instance.type
            instance._old_bank = old_instance.bank
            instance._old_account = old_instance.account
            instance._old_employee = old_instance.employee
            instance._old_inscription = old_instance.inscription
        except Transaction.DoesNotExist:
            instance._old_paid_amount = 0
            instance._old_type = None
    else:
        instance._old_paid_amount = 0
        instance._old_type = None


@receiver(post_save, sender=Transaction)
def update_balances_on_save(sender, instance, created, **kwargs):
    # Skip signal si demandé
    if getattr(instance, "_skip_signal", False):
        return
    # Ignorer les transactions d’ajustement
    if instance.is_adjustment:
        return

    def update_balance(obj, field_name, amount, operation):

        if not obj:
            return
        amount = Decimal(str(amount))
        current_balance = getattr(obj, field_name, Decimal('0.0'))
        # if operation == "plus":
        #     setattr(obj, field_name, current_balance + amount)
        # elif operation == "minus":
        #     setattr(obj, field_name, current_balance - amount)
        # obj.save()
        if operation == "plus":
            new_balance = current_balance + amount
        elif operation == "minus":
            new_balance = current_balance - amount
        else:
            new_balance = current_balance

        setattr(obj, field_name, new_balance)
        obj.save(update_fields=[field_name])

        return new_balance

    # Si c’est une nouvelle transaction
    if created:
        update_balance(instance.bank, "balance", instance.paid_amount, instance.type)
        update_balance(instance.account, "balance", instance.paid_amount, instance.type)
        # update_balance(instance.employee, "balance", instance.paid_amount, instance.type)
        emp_balance = update_balance(instance.employee, "balance", instance.paid_amount, instance.type)
        if emp_balance is not None:
            # instance._skip_signal = True
            Transaction.objects.filter(pk=instance.pk).update(
                sold_emp=emp_balance
            )

        update_balance(instance.inscription, "montant_pay", instance.paid_amount, instance.type)

    # Si c’est une mise à jour
    else:
        old_amount = getattr(instance, "_old_paid_amount", 0)
        old_type = getattr(instance, "_old_type", None)

        # On annule l'ancien effet
        if old_type:
            reverse_op = "minus" if old_type == "plus" else "plus"
            update_balance(instance._old_bank, "balance", old_amount, reverse_op)
            update_balance(instance._old_account, "balance", old_amount, reverse_op)
            update_balance(instance._old_employee, "balance", old_amount, reverse_op)
            update_balance(instance._old_inscription, "montant_pay", old_amount, reverse_op)

        # Puis on applique la nouvelle version
        update_balance(instance.bank, "balance", instance.paid_amount, instance.type)
        update_balance(instance.account, "balance", instance.paid_amount, instance.type)
        emp_balance = update_balance(instance.employee, "balance", instance.paid_amount, instance.type)
        if emp_balance is not None:
            # instance._skip_signal = True
            Transaction.objects.filter(pk=instance.pk).update(
                sold_emp=emp_balance
            )
        update_balance(instance.inscription, "montant_pay", instance.paid_amount, instance.type)


# Optionnel : si tu veux restaurer les soldes quand une transaction est supprimée
@receiver(post_delete, sender=Transaction)
def restore_balances_on_delete(sender, instance, **kwargs):
    def update_balance(obj, field_name, amount, operation):
        if not obj:
            return
        current_balance = getattr(obj, field_name, 0)
        if operation == "plus":
            setattr(obj, field_name, current_balance - amount)
        elif operation == "minus":
            setattr(obj, field_name, current_balance + amount)
        obj.save()

    update_balance(instance.bank, "balance", instance.paid_amount, instance.type)
    update_balance(instance.account, "balance", instance.paid_amount, instance.type)
    update_balance(instance.employee, "balance", instance.paid_amount, instance.type)
    update_balance(instance.inscription, "montant_pay", instance.paid_amount, instance.type)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def filter_transactions(request):
    return Response(_dailly_report(request))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dailly_pdf(request):
    """GET /api/daillys/pdf/?start_date=&end_date=&user_id= → the daily report as a PDF."""
    from .dailly_pdf import generate_dailly_pdf

    report = _dailly_report(request)
    username = None
    if request.GET.get("user_id"):   # same rule as the old print: name only when a user is selected
        u = Utilisateur.objects.filter(id=request.GET["user_id"]).first()
        username = (u.first_name or u.phone) if u else None
    f = report["filters"]
    # f["start_date"] / f["end_date"] are the dates actually used (today when none was chosen)
    pdf_bytes = generate_dailly_pdf(
        report["transactions"], report["totals"], report["before_balance"],
        f["start_date"], f["end_date"], username,
    )
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="dailly_{f["start_date"]}_{f["end_date"]}.pdf"'
    return response


# Account side of a bank → account transfer: no bank, so not cash. The bank side
# (listed with the transfer description) is the cash movement of the daily report.
NOT_CASH_TRANSFER_LEG = Q(transfer_ref__isnull=False, bank__isnull=True)


def _dailly_report(request):
    """Data of the daily report — shared by the JSON endpoint and the PDF."""
    today = date.today()

    # 🔹 Dates par défaut = aujourd’hui
    start_date = request.GET.get("start_date", today)
    end_date = request.GET.get("end_date", today)

    # 🔹 Utilisateur: admin_g choisit un utilisateur ou «الكل» (pas de user_id → tous les utilisateurs);
    #    les autres rôles ne voient que leurs propres opérations.
    role = getattr(getattr(request.user, "role", None), "title", None)
    if role == "admin_g" or request.user.is_superuser:
        user_id = request.GET.get("user_id") or None
    else:
        user_id = request.user.id

    # Bank transfers belong to the bank's owner, not the transfer creator
    if user_id:
        tx_user_filter = (
            Q(transfer_ref__isnull=True, user_id=user_id) |
            Q(transfer_ref__isnull=False, bank__user_id=user_id)
        )
    else:
        tx_user_filter = Q()

    # ---- Transactions dans l'intervalle ----
    # opening balances (الرصيد الافتتاحي) are not operations of the day: never listed here
    transactions = Transaction.objects.filter(
        date__date__gte=start_date,
        date__date__lte=end_date,
        is_paiy_month=False,
        is_opening=False,
    ).filter(tx_user_filter).exclude(NOT_CASH_TRANSFER_LEG).order_by("date")

    # every nested object of TransactionSerializer loaded in bulk (was ~9 queries per row)
    student_paths = ("student", "inscription__student")
    rows = transactions.select_related(
        "bank__user", "agent__user_account", "account__category", "garant__account__category",
        "employee__branche", "employee__job", "inscription__activity",
        *[f"{p}__{r}" for p in student_paths for r in ("level", "branche", "classe__branche", "agent__user_account")],
    ).prefetch_related(
        "receipt_payments__receipt",
        *[f"{p}__classe__employees__{r}" for p in student_paths for r in ("branche", "job")],
    )
    student_ids = set()
    for tx in rows:
        student_ids.update(i for i in (tx.student_id, tx.inscription.student_id if tx.inscription else None) if i)
    last_ahzab = dict(
        MonthlyReport.objects.filter(student_id__in=student_ids, ahzab__isnull=False).exclude(ahzab="")
        .order_by("student_id", "-created_at").distinct("student_id").values_list("student_id", "ahzab")
    )
    # no "request" in the context: photo URLs stay relative, as before
    serializer = TransactionSerializer(rows, many=True, context={"last_ahzab": last_ahzab})

    # ---- Totaux période ----
    total_plus_bank = transactions.filter(type="plus").exclude(bank__category=1)\
        .aggregate(s=Sum("paid_amount"))["s"] or 0

    total_minus_bank = transactions.filter(type="minus").exclude(bank__category=1)\
        .aggregate(s=Sum("paid_amount"))["s"] or 0

    total_plus_fund = transactions.filter(type="plus", bank__category=1)\
        .aggregate(s=Sum("paid_amount"))["s"] or 0

    total_minus_fund = transactions.filter(type="minus", bank__category=1)\
        .aggregate(s=Sum("paid_amount"))["s"] or 0

    # ---- Solde avant start_date ----
    # A bank's opening balance is money already there: it counts in the previous balance
    # (from its date on), never as an entry of the period. An account's opening balance
    # (no bank) is not cash and stays out.
    before_tx = Transaction.objects.filter(
        Q(date__date__lt=start_date, is_opening=False) |
        Q(is_opening=True, bank__isnull=False, date__date__lte=end_date)
    ).filter(tx_user_filter).exclude(NOT_CASH_TRANSFER_LEG)

    before_plus_bank = before_tx.filter(type="plus").exclude(bank__category=1)\
        .aggregate(s=Sum("paid_amount"))["s"] or 0

    before_minus_bank = before_tx.filter(type="minus").exclude(bank__category=1)\
        .aggregate(s=Sum("paid_amount"))["s"] or 0

    before_plus_fund = before_tx.filter(type="plus", bank__category=1)\
        .aggregate(s=Sum("paid_amount"))["s"] or 0

    before_minus_fund = before_tx.filter(type="minus", bank__category=1)\
        .aggregate(s=Sum("paid_amount"))["s"] or 0

    return {
        "filters": {
            "start_date": str(start_date),
            "end_date": str(end_date),
            "user_id": user_id
        },
        "transactions": serializer.data,
        "totals": {
            "fund": {
                "plus": float(total_plus_fund),
                "minus": float(total_minus_fund),
                "balance": float(total_plus_fund - total_minus_fund),
            },
            "bank": {
                "plus": float(total_plus_bank),
                "minus": float(total_minus_bank),
                "balance": float(total_plus_bank - total_minus_bank),
            }
        },
        "before_balance": {
            "fund": float(before_plus_fund - before_minus_fund),
            "bank": float(before_plus_bank - before_minus_bank),
            "total": float(
                (before_plus_fund - before_minus_fund) +
                (before_plus_bank - before_minus_bank)
            )
        }
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def filter_transactions_modfier(request):
    today = date.today()

    # 🔹 Dates par défaut = aujourd’hui
    start_date = request.GET.get("start_date", today)
    end_date = request.GET.get("end_date", today)

    # 🔹 Utilisateur par défaut = user connecté
    user_id = request.GET.get("user_id", request.user.id)

    # ---- Transactions dans l'intervalle ----
    transactions = Transaction.objects.filter(
        date__date__gte=start_date,
        date__date__lte=end_date,
        user_id=user_id,
        month__isnull=True,
        is_adjustment=False
    ).order_by("date")

    serializer = TransactionSerializer(transactions, many=True)

    return Response({
        "results": serializer.data
    })


@api_view(['GET'])
def filter_transactions_account(request):
    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")
    account_id = request.GET.get("account_id")
    employee_id = request.GET.get("employee_id")
    bank_id = request.GET.get("bank_id")

    if not start_date or not end_date:
        return Response({"error": "Both start_date and end_date are required"}, status=400)

    # ---- Transactions dans l'intervalle ----
    transactions = Transaction.objects.select_related('bank').filter(
        date__date__gte=start_date,
        date__date__lte=end_date
    ).order_by("date")

    if account_id:
        transactions = transactions.filter(account_id=account_id)

    if employee_id:
        transactions = transactions.filter(employee_id=employee_id)

    if bank_id:
        transactions = transactions.filter(bank_id=bank_id)

    # Pin opening-balance transaction first (always visible regardless of date filter)
    opening_txns = []
    if account_id:
        opening_qs = Transaction.objects.select_related('bank').filter(
            Q(is_opening=True) | Q(description='الرصيد الافتتاحي'),
            account_id=account_id,
        ).exclude(id__in=transactions.values_list('id', flat=True))
        opening_txns = list(opening_qs)

    all_txns = opening_txns + list(transactions)
    serializer = TransactionPreviewSerializer(all_txns, many=True)

    # ---- Totaux période ----
    total_plus = transactions.filter(type="plus").aggregate(s=Sum("paid_amount"))["s"] or 0
    total_minus = transactions.filter(type="minus").aggregate(s=Sum("paid_amount"))["s"] or 0
    # ---- Employee info ----
    employee_data = None
    if employee_id:
        try:
            employee = Employee.objects.get(id=employee_id)
            employee_data = EmployeeSerializer(employee).data
        except Employee.DoesNotExist:
            employee_data = None

    return Response({
        "employee": employee_data,
        "transactions": serializer.data,
        "totals": {
            "plus": total_plus,
            "minus": total_minus
        },
    })


@api_view(['GET'])
def unpaid_students(request):
    branch_id = request.GET.get('branch_id')
    class_id = request.GET.get('class_id')
    year_id = request.GET.get('year_id')
    month = request.GET.get('month')
    month = int(month) if month else None

    if not year_id:
        return Response({"error": "year_id est obligatoire"}, status=400)

    try:
        academic_year = AcademicYear.objects.get(id=year_id)
    except AcademicYear.DoesNotExist:
        return Response({"error": "année académique non trouvée"}, status=404)

    students = Etudiant.objects.filter(
        is_inscrire=1,
        payment_nature='mensuel',
        etat='inscrit',
        is_active=True
    ).exclude(
        date_desectivation__isnull=False
    )

    if branch_id:
        students = students.filter(branche_id=branch_id)
    if class_id:
        students = students.filter(classe_id=class_id)

    result = []
    today = date.today()

    for student in students:
        payments_qs = Paiement.objects.filter(
            etudiant=student,
            academic_year=academic_year
        )
        payments_dict = {p.month: p for p in payments_qs}
        full_month_fee = Decimal(student.remaining or 0)

        total_unpaid = Decimal("0.00")
        months_unpaid = []

        # Date de départ : le mois d'inscription ou le début de l'année académique
        start_date = max(student.date_inscription, academic_year.start_date)
        end_date = min(today, academic_year.end_date)

        # Si inscription après le 25, commencer le mois suivant
        if start_date.day >= 26:
            if start_date.month == 12:
                current = date(start_date.year + 1, 1, 1)
            else:
                current = date(start_date.year, start_date.month + 1, 1)
        else:
            current = date(start_date.year, start_date.month, 1)

        while current <= end_date:
            month_number = current.month

            # Filtrage par mois si fourni
            if month and month_number != month:
                current = date(
                    current.year + 1 if current.month == 12 else current.year,
                    1 if current.month == 12 else current.month + 1,
                    1
                )
                continue

            month_name = ARABIC_MONTHS[month_number - 1]

            payment = payments_dict.get(month_number)
            if payment:
                month_remaining = max(Decimal("0.00"), Decimal(str(payment.remaining_amount or 0)))
            else:
                is_registration_month = (
                    current.year == student.date_inscription.year and
                    current.month == student.date_inscription.month
                )
                if is_registration_month:
                    days_in_month = monthrange(current.year, current.month)[1]
                    proportion = _inscription_month_proportion(student.date_inscription.day, days_in_month)
                    month_remaining = (full_month_fee * proportion).quantize(Decimal("0.01"))
                else:
                    month_remaining = full_month_fee

            if month_remaining > 0:
                months_unpaid.append(month_name)
                total_unpaid += month_remaining

            # Passer au mois suivant
            current = date(
                current.year + 1 if current.month == 12 else current.year,
                1 if current.month == 12 else current.month + 1,
                1
            )

        if total_unpaid > 0:
            result.append({
                "id": student.id,
                "student_name": student.student_name,
                "agent": {
                    "id": student.agent.id,
                    "name": student.agent.agent_name,
                    "phone": student.agent.phone
                } if student.agent else None,
                "branch_name": student.branche.nom,
                "class_name": student.classe.nom,
                "phone": student.agent.whatsapp_phone if student.agent and student.agent.whatsapp_phone else student.phone,
                "months_unpaid": ", ".join(months_unpaid),
                "unpaid_amount": float(total_unpaid),
                "date_inscription": student.date_inscription,
            })

    return Response(result)


@api_view(['GET'])
def unpaid_students_not_have_agent(request):
    branch_id = request.GET.get('branch_id')
    class_id = request.GET.get('class_id')
    year_id = request.GET.get('year_id')
    month = request.GET.get('month')
    month = int(month) if month else None

    if not year_id:
        return Response({"error": "year_id est obligatoire"}, status=400)

    try:
        academic_year = AcademicYear.objects.get(id=year_id)
    except AcademicYear.DoesNotExist:
        return Response({"error": "année académique non trouvée"}, status=404)

    is_residence_param = request.GET.get('is_residence', None)

    # 🔹 Étudiants actifs sans agent
    students = Etudiant.objects.filter(
        is_inscrire=1,
        payment_nature='mensuel',
        etat='inscrit',
        is_active=True,
        agent__isnull=True
    ).exclude(date_desectivation__isnull=False)

    if branch_id:
        students = students.filter(branche_id=branch_id)
    if class_id:
        students = students.filter(classe_id=class_id)

    result = []
    today = date.today()

    for student in students:
        payments_qs = Paiement.objects.filter(
            etudiant=student,
            academic_year=academic_year
        )
        payments_dict = {p.month: p for p in payments_qs}

        total_unpaid = Decimal("0.00")
        months_unpaid = []

        full_month_fee = Decimal(student.remaining or 0)
        start_date = max(student.date_inscription, academic_year.start_date)
        end_date = min(today, academic_year.end_date)

        # Commencer le calcul du mois suivant si inscription après le 25
        if start_date.day >= 26:
            if start_date.month == 12:
                current = date(start_date.year + 1, 1, 1)
            else:
                current = date(start_date.year, start_date.month + 1, 1)
        else:
            current = date(start_date.year, start_date.month, 1)

        while current <= end_date:
            month_number = current.month

            # Filtrage par mois si fourni
            if month and month_number != month:
                current = date(
                    current.year + 1 if current.month == 12 else current.year,
                    1 if current.month == 12 else current.month + 1,
                    1
                )
                continue

            month_name = ARABIC_MONTHS[month_number - 1]
            payment = payments_dict.get(month_number)

            if payment:
                # Use the stored remaining_amount — computed correctly at payment time
                # (accounts for proration, discounts, partial payments, fee changes)
                month_remaining = max(Decimal("0.00"), Decimal(str(payment.remaining_amount or 0)))
            else:
                # No payment record yet — calculate due with proration for registration month
                is_registration_month = (
                    current.year  == student.date_inscription.year and
                    current.month == student.date_inscription.month
                )
                if is_registration_month:
                    days_in_month = monthrange(current.year, current.month)[1]
                    proportion = _inscription_month_proportion(student.date_inscription.day, days_in_month)
                    month_remaining = (full_month_fee * proportion).quantize(Decimal("0.01"))
                else:
                    month_remaining = full_month_fee

            if month_remaining > 0:
                months_unpaid.append(month_name)
                total_unpaid += month_remaining

            # Passer au mois suivant
            current = date(
                current.year + 1 if current.month == 12 else current.year,
                1 if current.month == 12 else current.month + 1,
                1
            )

        if total_unpaid > 0:
            result.append({
                "id": student.id,
                "student_name": student.student_name,
                "agent": None,  # Pas d'agent
                "branch_name": student.branche.nom if student.branche else None,
                "class_name": student.classe.nom if student.classe else None,
                "phone": student.phone,
                "months_unpaid": ", ".join(months_unpaid),
                "unpaid_amount": float(total_unpaid),
                "date_inscription": student.date_inscription,
            })

    return Response(result)


@api_view(['GET'])
def unpaid_by_agent(request):
    year_id = request.GET.get('year_id')
    month = request.GET.get('month')
    branch_id = request.GET.get('branch_id')
    class_id = request.GET.get('class_id')

    # Conversion sécurisée du mois
    if month in [None, "", "null", "undefined"]:
        month = None
    else:
        month = int(month)

    if not year_id:
        return Response({"error": "year_id est obligatoire"}, status=400)

    try:
        academic_year = AcademicYear.objects.get(id=year_id)
    except AcademicYear.DoesNotExist:
        return Response({"error": "année académique non trouvée"}, status=404)

    students = Etudiant.objects.filter(
        is_inscrire=1,
        payment_nature='mensuel',
        etat='inscrit',
        is_active=True,
        agent__isnull=False
    ).exclude(date_desectivation__isnull=False).select_related('agent', 'branche', 'classe')

    user = request.user
    is_admin_g = user.role and user.role.title == 'admin_g'

    if branch_id:
        students = students.filter(branche_id=branch_id)
    elif not is_admin_g:
        user_branches = user.branches.values_list('id', flat=True)
        if user_branches:
            students = students.filter(branche_id__in=user_branches)

    if class_id:
        students = students.filter(classe_id=class_id)

    agents = {}
    today = date.today()

    for student in students:
        payments_qs = Paiement.objects.filter(
            etudiant=student,
            academic_year=academic_year
        )
        payments_dict = {p.month: p for p in payments_qs}

        total_unpaid = Decimal("0.00")
        months_unpaid = []

        full_month_fee = Decimal(student.remaining or 0)
        start_date = max(student.date_inscription, academic_year.start_date)
        end_date = min(today, academic_year.end_date)

        # Commencer à calculer à partir du mois suivant si inscription après le 25
        if start_date.day >= 26:
            if start_date.month == 12:
                current = date(start_date.year + 1, 1, 1)
            else:
                current = date(start_date.year, start_date.month + 1, 1)
        else:
            current = date(start_date.year, start_date.month, 1)

        while current <= end_date:
            month_number = current.month

            # Filtrage par mois si fourni
            if month and month_number != month:
                # passer au mois suivant
                if current.month == 12:
                    current = date(current.year + 1, 1, 1)
                else:
                    current = date(current.year, current.month + 1, 1)
                continue

            month_name = ARABIC_MONTHS[month_number - 1]
            payment = payments_dict.get(month_number)

            if payment:
                # Trust the stored remaining_amount — set correctly at payment time
                month_remaining = max(Decimal("0.00"), Decimal(str(payment.remaining_amount or 0)))
            else:
                # No payment yet — prorate the registration month
                is_registration_month = (
                    current.year  == student.date_inscription.year and
                    current.month == student.date_inscription.month
                )
                if is_registration_month:
                    days_in_month = monthrange(current.year, current.month)[1]
                    proportion = _inscription_month_proportion(student.date_inscription.day, days_in_month)
                    month_remaining = (full_month_fee * proportion).quantize(Decimal("0.01"))
                else:
                    month_remaining = full_month_fee

            if month_remaining > 0:
                months_unpaid.append(month_name)
                total_unpaid += month_remaining

            # passer au mois suivant
            if current.month == 12:
                current = date(current.year + 1, 1, 1)
            else:
                current = date(current.year, current.month + 1, 1)

        if total_unpaid > 0:
            agent_id = student.agent.id
            if agent_id not in agents:
                agents[agent_id] = {
                    "agent_id": agent_id,
                    "agent_name": student.agent.agent_name,
                    "agent_phone": student.agent.phone,
                    "whatsapp_phone": student.agent.whatsapp_phone,
                    "students": []
                }

            agents[agent_id]["students"].append({
                "student_id": student.id,
                "student_name": student.student_name,
                "month_fee": float(student.remaining or 0),
                "phone": student.agent.whatsapp_phone if student.agent and student.agent.whatsapp_phone else student.phone,
                "months_unpaid": ", ".join(months_unpaid),
                "unpaid_amount": float(total_unpaid),
                "date_inscription": student.date_inscription,
                "branch_name": student.branche.nom if student.branche else "",
                "class_name": student.classe.nom if student.classe else ""
            })

    result = list(agents.values())
    # Attach last_reminder_sent from the Agent model
    agent_objs = {a.id: a for a in Agent.objects.filter(id__in=[r['agent_id'] for r in result])}
    for r in result:
        agent_obj = agent_objs.get(r['agent_id'])
        r['last_reminder_sent'] = agent_obj.last_reminder_sent.isoformat() if agent_obj and agent_obj.last_reminder_sent else None
    return Response(result)


@api_view(['POST'])
def quick_pay(request):
    """Process payment without generating a receipt — creates Paiement + Transaction only."""
    data      = request.data
    payments  = data.get('payments', [])   # [{student, month, academic_year, due_amount, paid_amount, month_name_ar}]
    bank_id   = data.get('bank')
    agent_id  = data.get('agent_id')
    agent_name = data.get('agent_name', '')

    if not payments or not bank_id:
        return Response({'error': 'payments and bank are required'}, status=400)

    with transaction.atomic():
        total_due  = sum(Decimal(str(p['due_amount']))  for p in payments)
        total_paid = sum(Decimal(str(p['paid_amount'])) for p in payments)
        total_remaining = max(Decimal('0.00'), total_due - total_paid)

        months_str = ', '.join(str(p['month']) for p in payments)
        months_ar  = ', '.join(p.get('month_name_ar', str(p['month'])) for p in payments)

        if agent_id:
            desc = f"دفع سريع — الوكيل {agent_name} — الأشهر: {months_ar}"
        else:
            student_name = Etudiant.objects.get(pk=payments[0]['student']).student_name if payments else ''
            desc = f"دفع سريع — الطالب(ة) {student_name} — الأشهر: {months_ar}"

        # Transaction (accounting record)
        Transaction.objects.create(
            student=None,
            agent_id=agent_id,
            month=months_str,
            due_amount=total_due,
            paid_amount=total_paid,
            remaining_amount=total_remaining,
            date=timezone.now(),
            description=desc,
            bank_id=bank_id,
            user=request.user
        )

        # Paiement records (cumulative per student/month)
        for p in payments:
            student = Etudiant.objects.get(pk=p['student'])
            paiement, created = Paiement.objects.get_or_create(
                etudiant=student,
                academic_year_id=p['academic_year'],
                month=p['month'],
                defaults={
                    'due_amount':       Decimal(str(p['due_amount'])),
                    'paid_amount':      Decimal(str(p['paid_amount'])),
                    'remaining_amount': max(Decimal('0.00'), Decimal(str(p['due_amount'])) - Decimal(str(p['paid_amount']))),
                    'bank_id':   bank_id,
                    'agent_id':  agent_id,
                    'user':      request.user,
                }
            )
            if not created:
                paiement.paid_amount += Decimal(str(p['paid_amount']))
                paiement.remaining_amount = max(Decimal('0.00'), paiement.due_amount - paiement.paid_amount)
                paiement.bank_id  = bank_id
                paiement.agent_id = agent_id
                paiement.user     = request.user
                paiement.save()

    return Response({'message': 'تم الدفع بنجاح'})


@api_view(['GET'])
def unpaid_suspended(request):
    """Suspended students (etat='suspendu') who still have unpaid months."""
    year_id   = request.GET.get('year_id')
    month     = request.GET.get('month')
    branch_id = request.GET.get('branch_id')
    class_id  = request.GET.get('class_id')
    agent_id  = request.GET.get('agent_id')

    if month in [None, "", "null", "undefined"]:
        month = None
    else:
        month = int(month)

    if not year_id:
        return Response({"error": "year_id est obligatoire"}, status=400)

    try:
        academic_year = AcademicYear.objects.get(id=year_id)
    except AcademicYear.DoesNotExist:
        return Response({"error": "année académique non trouvée"}, status=404)

    students = Etudiant.objects.filter(
        is_inscrire=1,
        payment_nature='mensuel',
        etat='suspendu',
        is_active=True,
        date_desectivation__isnull=False,
    ).select_related('agent', 'branche', 'classe')

    user = request.user
    is_admin_g = user.role and user.role.title == 'admin_g'

    if branch_id:
        students = students.filter(branche_id=branch_id)
    elif not is_admin_g:
        user_branches = user.branches.values_list('id', flat=True)
        if user_branches:
            students = students.filter(branche_id__in=user_branches)

    if class_id:
        students = students.filter(classe_id=class_id)

    if agent_id:
        students = students.filter(agent_id=agent_id)

    result = []

    for student in students:
        suspend_date    = student.date_desectivation
        full_month_fee  = Decimal(student.remaining or 0)
        registration_date = student.date_inscription

        # Enrollment window clipped to academic year
        period_start = max(registration_date, academic_year.start_date)
        period_end   = min(suspend_date, academic_year.end_date)

        if period_start > period_end:
            continue

        payments = Paiement.objects.filter(
            etudiant=student,
            academic_year=academic_year
        ).values('month', 'paid_amount', 'remaining_amount')
        payments_dict = {p['month']: p for p in payments}

        total_unpaid  = Decimal("0.00")
        months_unpaid = []

        cursor = date(period_start.year, period_start.month, 1)

        while cursor <= period_end.replace(day=1):
            m     = cursor.month
            year  = cursor.year
            payment = payments_dict.get(m)

            if month and m != month:
                cursor = date(year + 1, 1, 1) if m == 12 else date(year, m + 1, 1)
                continue

            days_in_month         = monthrange(year, m)[1]
            is_suspend_month      = (year == suspend_date.year and m == suspend_date.month)
            is_registration_month = (year == registration_date.year and m == registration_date.month)

            # Same proration logic as unpaid_months_until_suspend
            if is_registration_month and is_suspend_month:
                proportion  = _same_month_proportion(registration_date.day, suspend_date.day, days_in_month)
                due_amount  = (full_month_fee * proportion).quantize(Decimal("0.01"))
            elif is_registration_month:
                proportion = _inscription_month_proportion(registration_date.day, days_in_month)
                due_amount = (full_month_fee * proportion).quantize(Decimal("0.01"))
            elif is_suspend_month:
                proportion = Decimal(suspend_date.day) / Decimal(days_in_month)
                due_amount = (full_month_fee * proportion).quantize(Decimal("0.01"))
            else:
                due_amount = full_month_fee

            if payment:
                paid_amount = Decimal(payment['paid_amount'])
                if is_registration_month or is_suspend_month:
                    # Prorated months: recalculate from prorated due_amount
                    remaining_amount = due_amount - paid_amount
                else:
                    # Regular months: trust the stored remaining_amount (mirrors student_payments)
                    remaining_amount = Decimal(payment['remaining_amount'])
                if remaining_amount < 0:
                    remaining_amount = Decimal("0.00")
            else:
                paid_amount      = Decimal("0.00")
                remaining_amount = due_amount

            if remaining_amount > 0:
                months_unpaid.append(ARABIC_MONTHS[m - 1])
                total_unpaid += remaining_amount

            cursor = date(year + 1, 1, 1) if m == 12 else date(year, m + 1, 1)

        if total_unpaid > 0:
            result.append({
                "student_id":       student.id,
                "student_name":     student.student_name,
                "suspension_date":  str(suspend_date),
                "phone":            student.phone,
                "agent_id":         student.agent.id           if student.agent else None,
                "agent_name":       student.agent.agent_name   if student.agent else None,
                "agent_phone":      student.agent.phone        if student.agent else None,
                "whatsapp_phone":   student.agent.whatsapp_phone if student.agent and student.agent.whatsapp_phone else student.phone,
                "months_unpaid":    ", ".join(months_unpaid),
                "unpaid_amount":    float(total_unpaid),
                "branch_name":      student.branche.nom if student.branche else "",
                "class_name":       student.classe.nom  if student.classe  else "",
            })

    result.sort(key=lambda x: x["unpaid_amount"], reverse=True)
    return Response(result)


@api_view(['GET'])
def class_payment_stats(request):
    branch_id = request.GET.get('branch_id')
    month = request.GET.get('month')
    year_id = request.GET.get('year_id')

    students = Etudiant.objects.filter(
            is_inscrire=1,
            payment_nature='mensuel',
            etat='inscrit',
            is_active=True
        ).exclude(
            date_desectivation__isnull=False,
        ).select_related('classe')
    if branch_id:
        students = students.filter(branche_id=branch_id)

    if year_id:
        try:
            academic_year = AcademicYear.objects.get(id=year_id)
        except AcademicYear.DoesNotExist:
            return Response({"error": "année académique non trouvée"}, status=404)
    else:
        academic_year = None

    class_stats = defaultdict(lambda: {
        "class_name": "",
        "total_students": 0,
        "total_due": 0.0,
        "total_paid": 0.0,
        "total_unpaid": 0.0,
    })

    if month:
        # ── single month ──────────────────────────────────────────────
        target_month = int(month)

        for student in students:
            if not student.classe:
                continue

            classe_name = student.classe.nom
            monthly_fee = Decimal(student.remaining or 0)

            payments = Paiement.objects.filter(etudiant=student, month=target_month)
            if academic_year:
                payments = payments.filter(academic_year=academic_year)

            if (
                student.date_inscription.month == target_month and
                student.date_inscription.year == (academic_year.start_date.year if academic_year else student.date_inscription.year)
            ):
                days_in_month = monthrange(student.date_inscription.year, target_month)[1]
                remaining_days = days_in_month - student.date_inscription.day + 1
                month_due = monthly_fee * Decimal(remaining_days) / Decimal(days_in_month)
            else:
                month_due = monthly_fee

            if payments.exists():
                month_remaining = sum(Decimal(p.remaining_amount or 0) for p in payments)
                month_unpaid = max(month_remaining, Decimal(0))
                month_paid = month_due - month_unpaid
            else:
                month_unpaid = month_due
                month_paid = Decimal(0)

            stats = class_stats[classe_name]
            stats["class_name"] = classe_name
            stats["total_students"] += 1
            stats["total_due"] += float(month_due)
            stats["total_paid"] += float(month_paid)
            stats["total_unpaid"] += float(month_unpaid)

    else:
        # ── all months: aggregate the entire academic year ────────────
        if academic_year:
            # build ordered month list from start_date to end_date
            months_in_year = []
            m = academic_year.start_date.month
            end_m = academic_year.end_date.month
            while True:
                months_in_year.append(m)
                if m == end_m:
                    break
                m = m % 12 + 1
        else:
            months_in_year = [10, 11, 12, 1, 2, 3, 4, 5, 6, 7, 8, 9]

        # prefetch all relevant payments in one query
        all_payments_qs = Paiement.objects.filter(etudiant__in=students)
        if academic_year:
            all_payments_qs = all_payments_qs.filter(academic_year=academic_year)
        payments_map = defaultdict(list)
        for p in all_payments_qs:
            payments_map[(p.etudiant_id, p.month)].append(p)

        for student in students:
            if not student.classe:
                continue

            classe_name = student.classe.nom
            monthly_fee = Decimal(student.remaining or 0)

            stats = class_stats[classe_name]
            stats["class_name"] = classe_name
            stats["total_students"] += 1

            for target_m in months_in_year:
                enroll_m = student.date_inscription.month
                enroll_y = student.date_inscription.year
                ay_start_y = academic_year.start_date.year if academic_year else enroll_y

                if enroll_m == target_m and enroll_y == ay_start_y:
                    days_in_month = monthrange(enroll_y, target_m)[1]
                    remaining_days = days_in_month - student.date_inscription.day + 1
                    month_due = monthly_fee * Decimal(remaining_days) / Decimal(days_in_month)
                else:
                    month_due = monthly_fee

                month_payments = payments_map.get((student.id, target_m), [])
                if month_payments:
                    month_remaining = sum(Decimal(p.remaining_amount or 0) for p in month_payments)
                    month_unpaid = max(month_remaining, Decimal(0))
                    month_paid = month_due - month_unpaid
                else:
                    month_unpaid = month_due
                    month_paid = Decimal(0)

                stats["total_due"] += float(month_due)
                stats["total_paid"] += float(month_paid)
                stats["total_unpaid"] += float(month_unpaid)

    return Response(list(class_stats.values()))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def create_suspension(request):
    """
    Create a suspension record with unpaid months data
    Expected POST data:
    {
        "student_id": 3,
        "reason": "تأخر في الدفع",
        "suspend_date": "2026-01-27",
        "monthly_fee": 1200.00,
        "unpaid_months_data": [...]  # From unpaid_months_until_suspend endpoint
    }
    """
    try:
        data = request.data
        
        # Validate required fields
        required_fields = ['student_id', 'reason', 'suspend_date', 'monthly_fee', 'unpaid_months_data']
        for field in required_fields:
            if field not in data:
                return Response(
                    {"error": f"الحقل '{field}' مطلوب"},
                    status=400
                )
        
        # Get student
        try:
            student = Etudiant.objects.get(id=data['student_id'])
        except Etudiant.DoesNotExist:
            return Response({"error": "الطالب غير موجود"}, status=404)
        
        # Parse dates and amounts
        try:
            suspend_date = date.fromisoformat(data['suspend_date'])
            monthly_fee = Decimal(str(data['monthly_fee']))
        except (ValueError, TypeError):
            return Response({"error": "تاريخ أو مبلغ غير صالح"}, status=400)
        
        # Calculate total unpaid from unpaid_months_data
        unpaid_months = data.get('unpaid_months_data', [])
        total_unpaid = sum(
            Decimal(str(month.get('remaining_amount', 0)))
            for month in unpaid_months
        )
        
        kind = data.get('kind') or 'temporary'
        if kind not in dict(Suspension.KIND_CHOICES):
            return Response({"error": "نوع الانقطاع غير صالح"}, status=400)

        # Create suspension record
        with transaction.atomic():
            suspension = Suspension.objects.create(
                student=student,
                kind=kind,
                reason=data['reason'],
                suspend_date=suspend_date,
                monthly_fee=monthly_fee,
                total_unpaid=total_unpaid,
                unpaid_months_data=unpaid_months,
                created_by=request.user,
                notes=data.get('notes', '')
            )
            
            # Update student status (optional)
            student.is_suspended = True
            student.suspension_reason = data['reason']
            student.date_desectivation = suspend_date
            student.etat = "suspendu"
            student.save()
        
        # Serialize and return response
        serializer = SuspensionSerializer(suspension)
        
        return Response({
            "success": True,
            "message": "تم تعليق الطالب بنجاح",
            "suspension_id": suspension.id,
            "data": serializer.data
        })
        
    except Exception as e:
        return Response(
            {"error": f"حدث خطأ: {str(e)}"},
            status=500
        )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def reactivate_student(request, student_id):
    """
    Réactive un étudiant, même si aucune suspension n'existe.
    """
    try:
        student = Etudiant.objects.get(id=student_id)
        reactivation_date = date.fromisoformat(
            request.data.get('reactivation_date', date.today().isoformat())
        )

        # 🔹 Essayer de récupérer la suspension active (prendre la plus récente si plusieurs)
        suspension = Suspension.objects.filter(student=student, status='active').order_by('-id').first()
        if suspension:
            unpaid_months = suspension.unpaid_months_data or []
            monthly_fee = suspension.monthly_fee or 0
            suspension_exists = True
        else:
            unpaid_months = []
            monthly_fee = request.data.get('month_fee', 0)
            suspension_exists = False

        created_count = 0

        # =====================================================
        # 1️⃣ Créer les Paiements si suspension existait
        # =====================================================
        for item in unpaid_months:
            month = int(item["month"])
            academic_year_label = item["academic_year"]

            academic_year = AcademicYear.objects.filter(year=academic_year_label).first()
            if not academic_year:
                academic_year = AcademicYear.objects.filter(name=academic_year_label).first()
            if not academic_year:
                continue

            due_amount = Decimal(str(item["due_amount"]))
            paid_amount = Decimal(str(item.get("paid_amount", 0)))
            remaining_amount = Decimal(str(item["remaining_amount"]))

            Paiement.objects.get_or_create(
                etudiant=student,
                academic_year=academic_year,
                month=month,
                defaults={
                    "due_amount": due_amount,
                    "paid_amount": paid_amount,
                    "remaining_amount": remaining_amount,
                    "user": request.user
                }
            )
            created_count += 1

        # =====================================================
        # 2️⃣ Mettre à jour toutes les suspensions actives
        # =====================================================
        if suspension_exists:
            suspension.status = 'completed'
            suspension.reactivation_date = reactivation_date
            suspension.reactivation_reason = request.data.get(
                'reason', 'إعادة تنشيط الطالب'
            )
            suspension.save()
            # Close any other duplicate active suspensions
            Suspension.objects.filter(student=student, status='active').update(
                status='completed',
                reactivation_date=reactivation_date,
            )

        # =====================================================
        # 3️⃣ Mettre à jour l'étudiant
        # =====================================================
        student.suspension_reason = ''
        student.date_desectivation = None
        student.date_inscription = reactivation_date
        student.etat = "inscrit"
        student.save()

        return Response({
            "success": True,
            "message": "تم إعادة تنشيط الطالب بنجاح",
            "months_restored": created_count,
            "suspension_exists": suspension_exists
        })

    except Etudiant.DoesNotExist:
        return Response({"error": "الطالب غير موجود"}, status=404)
    except Exception as e:
        return Response({"error": str(e)}, status=400)


@api_view(['GET'])
def get_receipt_by_id(request):
    receipt_id = request.GET.get('receipt_id')

    try:
        receipt = Receipt.objects.select_related(
            'student__classe', 'student__branche',
            'agent', 'garant__account', 'employee',
            'account__category', 'academic_year', 'created_by'
        ).get(receipt_id=receipt_id)
    except Receipt.DoesNotExist:
        return Response({"message": "no receipt"}, status=404)

    # Agent receipts use PaiementTransations; student/garant receipts use Transaction
    if receipt.agent:
        paiements = list(PaiementTransations.objects.filter(
            receipt=receipt
        ).select_related('bank', 'etudiant', 'etudiant__classe'))
        first_bank = paiements[0].bank if paiements and paiements[0].bank else None
        payments_data = [
            {
                "id": p.id,
                "student": p.etudiant.id if p.etudiant else None,
                "student_name": p.etudiant.student_name if p.etudiant else None,
                "classe": p.etudiant.classe.nom if p.etudiant and p.etudiant.classe else None,
                "month_name_ar": convert_months_to_ar_m(str(p.month)),
                "paid_amount": p.paid_amount,
                "due_amount": p.due_amount,
                "remaining_amount": p.remaining_amount,
            }
            for p in paiements if p.month
        ]
        extras_data = [
            {"id": p.id, "amount": p.paid_amount, "des": p.description}
            for p in paiements if not p.month
        ]
        total_remaining = sum(p.remaining_amount for p in paiements)
        total_due = sum(p.due_amount for p in paiements)
    else:
        payments = list(Transaction.objects.filter(
            receipt_payments__receipt=receipt
        ).select_related('bank'))
        first_bank = payments[0].bank if payments and payments[0].bank else None
        payments_data = [
            {
                "id": p.id,
                "month": p.month,
                "month_name_ar": convert_months_to_ar(p.month),
                "paid_amount": p.paid_amount,
                "due_amount": p.due_amount,
                "remaining_amount": p.remaining_amount,
            }
            for p in payments if p.month
        ]
        extras_data = [
            {"id": p.id, "amount": p.paid_amount, "des": p.description}
            for p in payments if not p.month
        ]
        total_remaining = sum(p.remaining_amount for p in payments)
        total_due = sum(p.due_amount for p in payments)

    student = receipt.student
    data = {
        "receipt_id": receipt.receipt_id,
        "receipt_date": receipt.receipt_date,
        "total_amount": receipt.total_amount,
        "created_by": receipt.created_by.first_name if receipt.created_by else None,
        "academic_year": {"year": receipt.academic_year.year if receipt.academic_year else None},
        "student": {
            "id": student.id,
            "student_name": student.student_name,
            "classe": {"nom": student.classe.nom} if student.classe else None,
            "branche": {"nom": student.branche.nom} if student.branche else None,
            "phone": student.phone,
        } if student else None,
        "agent": {
            "id": receipt.agent.id,
            "agent_name": receipt.agent.agent_name,
            "phone": receipt.agent.phone if hasattr(receipt.agent, 'phone') else None,
        } if receipt.agent else None,
        "garant": {
            "id": receipt.garant.id,
            "name": receipt.garant.name,
            "phone": receipt.garant.phone,
            "account_name": receipt.garant.account.name if receipt.garant.account else None,
        } if receipt.garant else None,
        "employee": {
            "id": receipt.employee.id,
            "full_name": receipt.employee.full_name,
            "phone": receipt.employee.phone,
            "number": receipt.employee.number,
        } if receipt.employee else None,
        "account": {
            "id": receipt.account.id,
            "name": receipt.account.name,
            "number": receipt.account.number,
            "category_name": receipt.account.category.name if receipt.account.category else None,
        } if receipt.account else None,
        "bank": {
            "id": first_bank.id,
            "bank_name": first_bank.bank_name,
            "category": first_bank.category,
        } if first_bank else None,
        "total_remaining": total_remaining,
        "total_due": total_due,
        "payments": payments_data,
        "extras": extras_data,
    }
    return Response(data)


@api_view(['GET'])
def get_last_receipt(request):
    student_id = request.GET.get('student_id')
    agent_id = request.GET.get('agent_id')

    receipt = None

    if student_id:
        receipt = Receipt.objects.filter(student_id=student_id).order_by('-receipt_date', '-receipt_id').first()

    elif agent_id:
        receipt = Receipt.objects.filter(agent_id=agent_id).order_by('-receipt_date', '-receipt_id').first()

    if not receipt:
        return Response({"message": "no receipt"})

    payments = Transaction.objects.filter(
        receipt_payments__receipt=receipt
    ).select_related('bank')

    data = {
        "receipt_id": receipt.receipt_id,
        "receipt_date": receipt.receipt_date,
        "total_amount": receipt.total_amount,
        "created_by": receipt.created_by.first_name if receipt.created_by else None,
        "academic_year": {"year" : receipt.academic_year.year if receipt.academic_year else None},

        "student": {
            "id": receipt.student.id,
            "student_name": receipt.student.student_name,
            "classe": {"nom": receipt.student.classe.nom },
            "branche": {"nom": receipt.student.branche.nom },
            "phone": (
                receipt.student.agent.phone
                if getattr(receipt.student, 'agent', None) and receipt.student.agent.phone
                else receipt.student.phone
            ) or '',
        } if receipt.student else None,
        "bank": {
            "id": payments[0].bank.id,
            "bank_name": payments[0].bank.bank_name,
            "category": payments[0].bank.category,
        } if payments[0].bank else None,
        "total_remaining": sum(p.remaining_amount for p in payments),
        "total_due": sum(p.due_amount for p in payments),

        "payments": [
            {
                "id": p.id,
                "month": p.month,
                "month_name_ar": convert_months_to_ar(p.month),
                "paid_amount": p.paid_amount,
                "due_amount": p.due_amount,
                "remaining_amount": p.remaining_amount,
            }
            for p in payments if p.month
        ],
        "extras": [
            {
                "id": p.id,
                "amount": p.paid_amount,
                "des": p.description,
            }
            for p in payments if not p.month
        ]
    }

    return Response(data)

      
@api_view(['GET'])
def get_last_agent_receipt(request):
    agent_id = request.GET.get('agent_id')

    receipt = None

    if agent_id:
        receipt = Receipt.objects.filter(agent_id=agent_id).order_by('-receipt_date', '-receipt_id').first()

    if not receipt:
        return Response({"message": "no receipt"})

    payments = PaiementTransations.objects.filter(
        receipt=receipt
    ).select_related('bank')

    data = {
        "receipt_id": receipt.receipt_id,
        "receipt_date": receipt.receipt_date,
        "total_amount": receipt.total_amount,
        "created_by": receipt.created_by.first_name if receipt.created_by else None,
        "academic_year": {"year" : receipt.academic_year.year if receipt.academic_year else None},

        "bank": {
            "id": payments[0].bank.id,
            "bank_name": payments[0].bank.bank_name,
            "category": payments[0].bank.category,
        } if payments[0].bank else None,
        "total_remaining": sum(p.remaining_amount for p in payments),
        "total_due": sum(p.due_amount for p in payments),

        "payments": [
            {
                "student": p.etudiant.id if p.etudiant else None,
                "student_name": p.etudiant.student_name if p.etudiant else None,
                "classe": p.etudiant.classe.nom if p.etudiant and p.etudiant.classe else None,
                "month_name_ar": convert_months_to_ar_m(str(p.month)),
                "paid_amount": p.paid_amount,
                "due_amount": p.due_amount,
                "remaining_amount": p.remaining_amount,
            }
            for p in payments if p.month
        ],
        "extras": [
            {
                "id": p.id,
                "amount": p.paid_amount,
                "des": p.description,
            }
            for p in payments if not p.month
        ]
    }

    return Response(data)

    


# ─────────────────────────────────────────────
# Delivery Receipt
# ─────────────────────────────────────────────

class DeliveryPeriodViewSet(viewsets.ModelViewSet):
    queryset = DeliveryPeriod.objects.all()
    serializer_class = DeliveryPeriodSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = DeliveryPeriod.objects.all()
        ay = self.request.query_params.get('academic_year')
        if ay:
            qs = qs.filter(academic_year_id=ay)
        return qs


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def delivery_receipts_list(request):
    """GET /delivery-receipts/?classe=&period=&academic_year="""
    classe_id    = request.GET.get('classe')
    period_id    = request.GET.get('period')
    academic_year_id = request.GET.get('academic_year')

    qs = DeliveryReceipt.objects.filter(
        classe_id=classe_id,
        period_id=period_id,
        academic_year_id=academic_year_id
    ).select_related('student', 'period')

    serializer = DeliveryReceiptSerializer(qs, many=True)
    return Response(serializer.data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def delivery_receipts_bulk_save(request):
    """
    POST /delivery-receipts/save/
    Body: {
      classe: int, period: int, academic_year: int,
      rows: [{ student: int, reception_date: str|null, delivery_date: str|null, result: str, notes: str }]
    }
    """
    data = request.data
    classe_id        = data.get('classe')
    period_id        = data.get('period')
    academic_year_id = data.get('academic_year')
    rows             = data.get('rows', [])

    if not classe_id or not period_id or not academic_year_id:
        return Response({'detail': 'classe, period, academic_year requis'}, status=400)

    saved = []
    for row in rows:
        student_id = row.get('student')
        if not student_id:
            continue
        obj, _ = DeliveryReceipt.objects.update_or_create(
            student_id=student_id,
            classe_id=classe_id,
            period_id=period_id,
            defaults={
                'academic_year_id': academic_year_id,
                'reception_date': row.get('reception_date') or None,
                'delivery_date':  row.get('delivery_date')  or None,
                'result':  row.get('result', ''),
                'notes':   row.get('notes', ''),
                'created_by': request.user,
            }
        )
        saved.append(obj.id)

    return Response({'saved': len(saved)}, status=200)


class TehejiReportViewSet(viewsets.ModelViewSet):
    queryset = TehejiReport.objects.select_related('student').all()
    serializer_class = TehejiReportSerializer

    @action(detail=False, methods=['get'], url_path='bulk-get')
    def bulk_get(self, request):
        classe_id = request.query_params.get('classe')
        month = request.query_params.get('month')
        year = request.query_params.get('year')

        archived_qs = TehejiReport.objects.filter(
            archived_in_class_q(classe_id), month=month, year=year, is_archived=True)
        is_archived = archived_qs.exists()

        if is_archived:
            # frozen list: students archived in this class, even if moved since
            qs = archived_qs
        else:
            # live list; months archived in another class stay in that class's archive
            qs = TehejiReport.objects.filter(
                student__classe_id=classe_id, month=month, year=year).exclude(is_archived=True)
        qs = qs.select_related('student', 'student__classe', 'student__branche')

        data = []
        for r in qs:
            data.append({
                'id': r.id,
                'student': r.student_id,
                'student_name': r.student.student_name,
                'student_etat': r.student.etat,
                'month': r.month,
                'year': r.year,
                'louh': r.louh,
                'mahfouzat': r.mahfouzat,
                'ketaba': r.ketaba,
                'taqdir': r.taqdir,
                'notes': r.notes,
            })
            if is_archived:
                mark_moved(data[-1], r.student, classe_id)
        return Response({'reports': data, 'is_archived': is_archived})

    @action(detail=False, methods=['post'], url_path='bulk-archive')
    def bulk_archive(self, request):
        classe_id = request.data.get('classe')
        month = request.data.get('month')
        year = request.data.get('year')
        updated = TehejiReport.objects.filter(
            student__classe_id=classe_id, month=month, year=year, is_archived=False,
        ).exclude(
            louh='', mahfouzat='', ketaba='', taqdir='',
        ).update(is_archived=True, **archive_snapshot(classe_id))
        return Response({'archived': updated})

    @action(detail=False, methods=['post'], url_path='bulk-unarchive')
    def bulk_unarchive(self, request):
        classe_id = request.data.get('classe')
        month = request.data.get('month')
        year = request.data.get('year')
        updated = TehejiReport.objects.filter(
            archived_in_class_q(classe_id), month=month, year=year, is_archived=True,
        ).update(is_archived=False)
        return Response({'unarchived': updated})

    @action(detail=False, methods=['post'], url_path='bulk-save')
    def bulk_save(self, request):
        records = request.data
        # archived months are frozen: never overwritten (e.g. from a student's new class)
        frozen = set(TehejiReport.objects.filter(
            is_archived=True,
            student_id__in=[d.get('student') for d in records],
        ).values_list('student_id', 'month', 'year'))
        with transaction.atomic():
            for item in records:
                if (int(item['student']), item['month'], str(item['year'])) in frozen:
                    continue
                TehejiReport.objects.update_or_create(
                    student_id=item['student'],
                    month=item['month'],
                    year=item['year'],
                    defaults={
                        'louh': item.get('louh', ''),
                        'mahfouzat': item.get('mahfouzat', ''),
                        'ketaba': item.get('ketaba', ''),
                        'taqdir': item.get('taqdir', ''),
                        'notes': item.get('notes', ''),
                    }
                )
        return Response({'saved': len(records)})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def agent_unpaid_cards_summary(request):
    """
    Summary of payment status for the logged-in agent's students.
    Optional ?month=<1-12> to filter to a specific month.
    Returns: { total_paid, total_unpaid, student_count }
    """
    agent = getattr(request.user, 'agent_profile', None)
    if not agent:
        return Response({'detail': 'Not an agent account.'}, status=403)

    month = request.GET.get('month')
    if month in (None, '', 'null', 'undefined'):
        month = None
    else:
        try:
            month = int(month)
        except (ValueError, TypeError):
            month = None

    students = Etudiant.objects.filter(agent=agent, is_inscrire=1)
    student_ids = list(students.values_list('id', flat=True))

    payments_qs = Paiement.objects.filter(etudiant_id__in=student_ids)
    if month is not None:
        payments_qs = payments_qs.filter(month=month)

    total_paid      = payments_qs.aggregate(s=Sum('paid_amount'))['s'] or 0
    total_unpaid    = payments_qs.aggregate(s=Sum('remaining_amount'))['s'] or 0

    return Response({
        'total_paid':    float(total_paid),
        'total_unpaid':  float(total_unpaid),
        'student_count': students.count(),
    })
