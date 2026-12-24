from decimal import Decimal
from rest_framework import serializers
from .models import SchoolNotification, LibraryCategory, LibraryBook, Branche, Classe, Niveau, Agent, Etudiant, Mois, Exam, Paiement, Inscription, Garant, Attestation, GarantPaiement, SalaryPayment, Employee, Job, BankAccount, Receipt, ReceiptPayment, Utilisateur, Activity, AcademicYear, MonthlyReport, DailyAbsence, StudentFixedAbsence, AccountCategory, Account, Transaction, Permission, Suspension, AbsenceActivity, AbsElmhdara, Competition, Tasfiya, Juge, Participant, Evaluation, CompetitionLevel, PaiementTransations, EtudiantCertified, QuarterlyReport, EvaluationResult, EvaluationPeriod, EvaluationMonthResult, ExitCertificate, DeliveryReceipt, DeliveryPeriod, TehejiReport
from .models import normalize_mr_phone
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.exceptions import AuthenticationFailed as JWTAuthFailed


class SchoolNotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model  = SchoolNotification
        fields = ['id', 'title', 'body', 'image', 'notification_type', 'day_of_month', 'is_active', 'created_at']
        read_only_fields = ['created_at']


class LibraryCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model  = LibraryCategory
        fields = ['id', 'name']


class LibraryBookSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source='category.name', read_only=True)

    class Meta:
        model  = LibraryBook
        fields = ['id', 'title', 'description', 'category', 'category_name', 'pdf_file', 'created_at']
        read_only_fields = ['created_at', 'category_name']


class BrancheSerializer(serializers.ModelSerializer):
    total_inscrit = serializers.IntegerField(read_only=True)
    total_suspendu = serializers.IntegerField(read_only=True)
    total_en_attente = serializers.IntegerField(read_only=True)
    schedule_image = serializers.SerializerMethodField()

    def get_schedule_image(self, obj):
        if obj.schedule_image:
            return str(obj.schedule_image)  # relative path: 'schedules/filename.jpg'
        return None

    class Meta:
        model = Branche
        fields = [
            'id',
            'nom',
            'adresse',
            'schedule_image',
            'total_inscrit',
            'total_suspendu',
            'total_en_attente'
        ]

class ExamSerializer(serializers.ModelSerializer):
    class Meta:
        model = Exam
        fields = '__all__'

# Student.days tokens (English codes or Arabic names) -> Python weekday (Mon=0).
PRESENCE_DAY_TOKENS = {
    'mon': 0, 'tue': 1, 'wed': 2, 'thu': 3, 'fri': 4, 'sat': 5, 'sun': 6,
    'الإثنين': 0, 'الاثنين': 0, 'الثلاثاء': 1, 'الأربعاء': 2, 'الاربعاء': 2,
    'الخميس': 3, 'الجمعة': 4, 'السبت': 5, 'الأحد': 6, 'الاحد': 6,
}


def presence_weekdays(days):
    """Weekdays a student attends; empty/unknown -> every day."""
    found = {PRESENCE_DAY_TOKENS[t.strip()] for t in (days or '').split(',')
             if t.strip() in PRESENCE_DAY_TOKENS}
    return found or set(range(7))


def presence_days_in_month(student, month, academic_year):
    """Number of the student's presence days in a calendar month of the academic year."""
    import calendar
    month = int(month)
    start_year = academic_year.start_date.year
    year = start_year if month >= academic_year.start_date.month else start_year + 1
    wd = presence_weekdays(student.days)
    n_days = calendar.monthrange(year, month)[1]
    return sum(1 for d in range(1, n_days + 1)
               if calendar.weekday(year, month, d) in wd)


class AbsElmhdaraSerializer(serializers.ModelSerializer):
    class Meta:
        model = AbsElmhdara
        fields = '__all__'

    def validate(self, attrs):
        attrs = super().validate(attrs)
        inst = self.instance
        student = attrs.get('student', getattr(inst, 'student', None))
        month = attrs.get('month', getattr(inst, 'month', None))
        year = attrs.get('academic_year', getattr(inst, 'academic_year', None))
        if student and month and year:
            total = (attrs.get('num_ab_ac', getattr(inst, 'num_ab_ac', 0)) or 0) + \
                    (attrs.get('num_ab_no', getattr(inst, 'num_ab_no', 0)) or 0)
            limit = presence_days_in_month(student, month, year)
            if total > limit:
                raise serializers.ValidationError({
                    'num_ab_no': f'مجموع الغياب ({total}) يتجاوز أيام حضور الطالب في هذا الشهر ({limit})'
                })
        return attrs

class NiveauSerializer(serializers.ModelSerializer):
    student_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Niveau
        fields = ['id', 'level_name', 'price', 'student_count']

class AgentSerializer(serializers.ModelSerializer):
    has_account = serializers.SerializerMethodField()

    def get_has_account(self, obj):
        return hasattr(obj, 'user_account') and obj.user_account is not None

    def validate_phone(self, value):
        # Normalize first so '0022221212123' is caught as a duplicate of '21212123'.
        value = normalize_mr_phone(value)
        qs = Agent.objects.filter(phone=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            existing = qs.first()
            raise serializers.ValidationError(
                f'رقم الهاتف مستخدم مسبقاً من قبل الوكيل: {existing.agent_name}'
            )
        return value

    def validate_phone_2(self, value):
        return normalize_mr_phone(value)

    def validate_whatsapp_phone(self, value):
        return normalize_mr_phone(value)

    class Meta:
        model = Agent
        fields = '__all__'

class AbsenceActivitySerializer(serializers.ModelSerializer):
    class Meta:
        model = AbsenceActivity
        fields = '__all__'

class ActivitySerializer(serializers.ModelSerializer):
    students_count = serializers.IntegerField(read_only=True)
    class Meta:
        model = Activity
        fields = '__all__'

class EmployeeSerializer(serializers.ModelSerializer):
    branche = BrancheSerializer(read_only=True)
    branche_id = serializers.PrimaryKeyRelatedField(
        queryset=Branche.objects.all(), source='branche', write_only=True, required=False, allow_null=True
    )
    title = serializers.SerializerMethodField()


    class Meta:
        model = Employee
        fields = '__all__'
        
    def get_title(self, obj):
        if obj.job:
            return obj.job.get_title_display()
        return None

    def create(self, validated_data):
        return super().create(validated_data)

class ClasseSerializer(serializers.ModelSerializer):
    employees = EmployeeSerializer(many=True, read_only=True)
    branche = BrancheSerializer(read_only=True)

    branche_id = serializers.PrimaryKeyRelatedField(
        source='branche',
        queryset=Branche.objects.all(),
        write_only=True
    )

    total_inscrit = serializers.IntegerField(read_only=True)
    total_suspendu = serializers.IntegerField(read_only=True)
    total_en_attente = serializers.IntegerField(read_only=True)

    class Meta:
        model = Classe
        fields = [
            'id',
            'nom',
            'niveau',
            'branche',
            'branche_id',
            'employees',

            'total_inscrit',
            'total_suspendu',
            'total_en_attente',
        ]
        
class EtudiantSerializer(serializers.ModelSerializer):
    level = NiveauSerializer(read_only=True)
    classe = ClasseSerializer(read_only=True)
    branche = BrancheSerializer(read_only=True)
    agent = AgentSerializer(read_only=True)

    level_id = serializers.PrimaryKeyRelatedField(
        queryset=Niveau.objects.all(), source='level', write_only=True, required=False, allow_null=True
    )
    classe_id = serializers.PrimaryKeyRelatedField(
        queryset=Classe.objects.all(), source='classe', write_only=True, required=False, allow_null=True
    )
    branche_id = serializers.PrimaryKeyRelatedField(
        queryset=Branche.objects.all(), source='branche', write_only=True, required=False, allow_null=True
    )
    agent_id = serializers.PrimaryKeyRelatedField(
        queryset=Agent.objects.all(), source='agent', write_only=True, required=False, allow_null=True
    )
    last_ahzab = serializers.SerializerMethodField()

    class Meta:
        model = Etudiant
        fields = '__all__'
    
    def get_last_ahzab(self, obj):
        # list querysets annotate it (see with_etudiant_relations) → no query per row
        if hasattr(obj, '_last_ahzab'):
            return obj._last_ahzab
        # bulk lists (e.g. the daily report) pass {student_id: ahzab} in the context → no query per row
        known = self.context.get('last_ahzab') if hasattr(self, 'context') else None
        if known is not None:
            return known.get(obj.id)
        last_report = (MonthlyReport.objects
                       .filter(student=obj, ahzab__isnull=False)
                       .exclude(ahzab='')
                       .order_by('-created_at')
                       .first())
        return last_report.ahzab if last_report else None

class EtudiantLightSerializer(serializers.ModelSerializer):
    level_name  = serializers.CharField(source='level.level_name', read_only=True, default=None)
    level_price = serializers.DecimalField(source='level.price', max_digits=8, decimal_places=2, read_only=True, default=None)
    agent_name  = serializers.CharField(source='agent.agent_name', read_only=True, default=None)
    last_ahzab  = serializers.SerializerMethodField()

    class Meta:
        model = Etudiant
        fields = ['id', 'student_name', 'part_count', 'fees', 'remaining', 'date_count',
                  'level_name', 'level_price', 'agent_name', 'last_ahzab']

    def get_last_ahzab(self, obj):
        reports = getattr(obj, '_prefetched_reports', None)
        if reports is not None:
            for r in sorted(reports, key=lambda x: x.created_at, reverse=True):
                if r.ahzab:
                    return r.ahzab
            return None
        last = (MonthlyReport.objects
                .filter(student=obj, ahzab__isnull=False)
                .exclude(ahzab='')
                .order_by('-created_at')
                .first())
        return last.ahzab if last else None


class MoisSerializer(serializers.ModelSerializer):
    class Meta:
        model = Mois
        fields = '__all__'

class GarantPaiementSerializer(serializers.ModelSerializer):
    class Meta:
        model = GarantPaiement
        fields = '__all__'

class ReceiptSerializer(serializers.ModelSerializer):
    class Meta:
        model = Receipt
        fields = '__all__'

class ReceiptPaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReceiptPayment
        fields = '__all__'

class MonthlyReportSerializer(serializers.ModelSerializer):
    class Meta:
        model = MonthlyReport
        fields = '__all__'
class EvaluationPeriodSerializer(serializers.ModelSerializer):
    academic_year_name = serializers.CharField(source='academic_year.year', read_only=True)

    class Meta:
        model = EvaluationPeriod
        fields = '__all__'


class EvaluationResultSerializer(serializers.ModelSerializer):
    period_name  = serializers.CharField(source='period.name', read_only=True)
    student_name = serializers.CharField(source='student.student_name', read_only=True)
    student_etat = serializers.CharField(source='student.etat', read_only=True)

    class Meta:
        model = EvaluationResult
        fields = '__all__'

class EvaluationMonthResultSerializer(serializers.ModelSerializer):
    period_name  = serializers.CharField(source='period.name', read_only=True)
    student_name = serializers.CharField(source='student.student_name', read_only=True)
    student_etat = serializers.CharField(source='student.etat', read_only=True)

    class Meta:
        model = EvaluationMonthResult
        fields = '__all__'

class QuarterlyReportSerializer(serializers.ModelSerializer):
    class Meta:
        model = QuarterlyReport
        fields = '__all__'

class StudentFixedAbsenceSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student.student_name', read_only=True)
    classe_nom   = serializers.CharField(source='student.classe.nom', read_only=True, default=None)

    class Meta:
        model = StudentFixedAbsence
        fields = ['id', 'student', 'student_name', 'classe_nom', 'day', 'session', 'note']


class DailyAbsenceSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student.student_name', read_only=True)
    student_etat = serializers.CharField(source='student.etat', read_only=True)

    class Meta:
        model = DailyAbsence
        fields = '__all__'

class DailyAbsenceDetailSerializer(serializers.ModelSerializer):
    student_name  = serializers.CharField(source='student.student_name', read_only=True)
    classe_nom    = serializers.CharField(source='student.classe.nom', read_only=True, default=None)
    branche_nom   = serializers.CharField(source='student.branche.nom', read_only=True, default=None)
    agent_phone   = serializers.SerializerMethodField()

    class Meta:
        model = DailyAbsence
        fields = ['id', 'student', 'student_name', 'classe_nom', 'branche_nom',
                  'agent_phone', 'date', 'session', 'justified_absence', 'remark', 'agent_response', 'currentYear']

    def get_agent_phone(self, obj):
        if obj.student and obj.student.agent:
            return obj.student.agent.whatsapp_phone
        return None

class BankAccountSerializer(serializers.ModelSerializer):
    user_detail = serializers.SerializerMethodField(read_only=True)

    account_category_name = serializers.CharField(source='account_category.name', read_only=True, default=None)

    def get_user_detail(self, obj):
        if obj.user:
            return {'id': obj.user.id, 'first_name': obj.user.first_name, 'username': obj.user.username}
        return None

    class Meta:
        model = BankAccount
        fields = '__all__'

class AccountCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = AccountCategory
        fields = '__all__'

class AccountSerializer(serializers.ModelSerializer):
    category = AccountCategorySerializer(read_only=True)
    category_id = serializers.PrimaryKeyRelatedField(
        queryset=AccountCategory.objects.all(),
        source="category",
        write_only=True
    )
    class Meta:
        model = Account
        fields = '__all__'

    def validate_number(self, value):
        value = (value or '').strip()
        if value and not value.isdigit():
            raise serializers.ValidationError('رقم الحساب يجب أن يكون أرقاماً فقط')
        if value:
            qs = Account.objects.filter(number=value)
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError(f'رقم الحساب {value} مستعمل في حساب آخر')
        return value or None

    def validate(self, attrs):
        attrs = super().validate(attrs)
        # New account without a number: take the category's next number.
        if not self.instance and not attrs.get('number') and attrs.get('category'):
            attrs['number'] = attrs['category'].next_account_number()
        if not self.instance and not attrs.get('number'):
            raise serializers.ValidationError({'number': 'رقم الحساب مطلوب (حدد رقم البداية للفئة)'})
        return attrs

class SalaryPaymentSerializer(serializers.ModelSerializer):

    class Meta:
        model = SalaryPayment
        fields = '__all__'

class PaiementTransationsSerializer(serializers.ModelSerializer):

    class Meta:
        model = PaiementTransations
        fields = '__all__'

class PermissionSerializer(serializers.ModelSerializer):
    children = serializers.SerializerMethodField()

    class Meta:
        model = Permission
        fields = ['id', 'code', 'label', 'parent', 'children']

    def get_children(self, obj):
        job_permissions = self.context.get('job_permissions')

        if not job_permissions:
            return []

        children = obj.children.filter(id__in=job_permissions)

        return PermissionSerializer(
            children,
            many=True,
            context=self.context
        ).data

class JobSerializer(serializers.ModelSerializer):
    permissions = serializers.SerializerMethodField()
    permission_ids = serializers.PrimaryKeyRelatedField(
        queryset=Permission.objects.all(),
        many=True,
        write_only=True,
        source='permissions'
    )

    class Meta:
        model = Job
        fields = [
            'id',
            'title',
            'description',
            'permissions',      # for display
            'permission_ids',   # for create/update
        ]

    def get_permissions(self, obj):
        # a list of users repeats the same few roles: build each role's tree once per request
        cache = self.context.setdefault('_job_permissions_cache', {}) if isinstance(self.context, dict) else {}
        if obj.pk in cache:
            return cache[obj.pk]
        cache[obj.pk] = self._build_permissions(obj)
        return cache[obj.pk]

    def _build_permissions(self, obj):
        job_permissions = list(obj.permissions.values_list('id', flat=True))

        roots = Permission.objects.filter(
            parent__isnull=True,
            id__in=job_permissions
        )

        return PermissionSerializer(
            roots,
            many=True,
            context={'job_permissions': job_permissions}
        ).data

class PermissionTreeSerializer(serializers.ModelSerializer):
    children = serializers.SerializerMethodField()

    class Meta:
        model = Permission
        fields = ['id', 'code', 'label', 'children']

    def get_children(self, obj):
        children = obj.children.all()
        return PermissionTreeSerializer(children, many=True).data
        
class InscriptionSerializer(serializers.ModelSerializer):
    student = EtudiantSerializer(read_only=True)
    activity = ActivitySerializer(read_only=True)

    student_id = serializers.PrimaryKeyRelatedField(
        queryset=Etudiant.objects.all(), source='student', write_only=True, required=False
    )
    activity_id = serializers.PrimaryKeyRelatedField(
        queryset=Activity.objects.all(), source='activity', write_only=True, required=False
    )
    class Meta:
        model = Inscription
        fields = '__all__'

class GarantSerializer(serializers.ModelSerializer):
    account = AccountSerializer(read_only=True)

    account_id = serializers.PrimaryKeyRelatedField(
        queryset=Account.objects.all(), source='account', write_only=True, required=False
    )
    class Meta:
        model = Garant
        fields = '__all__'

class TransactionPreviewSerializer(serializers.ModelSerializer):
    """Lightweight serializer for preview/filter — only fields shown in the table."""
    bank = serializers.SerializerMethodField()

    class Meta:
        model = Transaction
        fields = ['id', 'date', 'description', 'type', 'paid_amount', 'bank']

    def get_bank(self, obj):
        if obj.bank_id is None:
            return None
        return {'id': obj.bank_id, 'bank_name': obj.bank.bank_name}


class TransactionSerializer(serializers.ModelSerializer):
    bank = BankAccountSerializer(read_only=True)
    bank_id = serializers.PrimaryKeyRelatedField(
        queryset=BankAccount.objects.all(), source='bank', write_only=True, required=False, allow_null=True
    )
    agent = AgentSerializer(read_only=True)
    agent_id = serializers.PrimaryKeyRelatedField(
        queryset=Agent.objects.all(), source='agent', write_only=True, required=False
    )
    garant = GarantSerializer(read_only=True)
    garant_id = serializers.PrimaryKeyRelatedField(
        queryset=Garant.objects.all(), source='garant', write_only=True, required=False
    )
    student = EtudiantSerializer(read_only=True)
    student_id = serializers.PrimaryKeyRelatedField(
        queryset=Etudiant.objects.all(), source='student', write_only=True, required=False
    )
    account = AccountSerializer(read_only=True)
    account_id = serializers.PrimaryKeyRelatedField(
        queryset=Account.objects.all(), source='account', write_only=True, required=False
    )
    employee = EmployeeSerializer(read_only=True)
    employee_id = serializers.PrimaryKeyRelatedField(
        queryset=Employee.objects.all(), source='employee', write_only=True, required=False
    )
    garant = GarantSerializer(read_only=True)
    garant_id = serializers.PrimaryKeyRelatedField(
        queryset=Garant.objects.all(), source='garant', write_only=True, required=False
    )
    inscription = InscriptionSerializer(read_only=True)
    inscription_id = serializers.PrimaryKeyRelatedField(
        queryset=Inscription.objects.all(), source='inscription', write_only=True, required=False
    )
    receipt_id = serializers.SerializerMethodField()

    class Meta:
        model = Transaction
        fields = '__all__'
        
    def get_receipt_id(self, obj):
        # .all() uses prefetch_related('receipt_payments__receipt') when present (first by pk, as before)
        payments = sorted(obj.receipt_payments.all(), key=lambda p: p.pk)
        return payments[0].receipt.receipt_id if payments else None

class UtilisateurRegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True)

    class Meta:
        model = Utilisateur
        fields = ['phone', 'password', 'role']

    def create(self, validated_data):
        password = validated_data.pop('password')
        user = Utilisateur(**validated_data)
        user.set_password(password)
        user.save()
        return user

class UtilisateurSerializer(serializers.ModelSerializer):
    role = JobSerializer(read_only=True)
    role_id = serializers.PrimaryKeyRelatedField(
        queryset=Job.objects.all(),
        source="role",
        write_only=True,
    )

    branches = BrancheSerializer(many=True, read_only=True)

    branch_ids = serializers.PrimaryKeyRelatedField(
        queryset=Branche.objects.all(),
        many=True,
        write_only=True,
        source='branches',
        required=False
    )

    extra_roles = JobSerializer(many=True, read_only=True)

    # suspended = account switched off, or the linked employee is «غير نشط»
    is_suspended = serializers.SerializerMethodField(read_only=True)

    def get_is_suspended(self, obj):
        if not obj.is_active:
            return True
        emp = getattr(obj, 'employee', None) if hasattr(obj, 'employee') else None
        return bool(emp is not None and not emp.is_actif)

    extra_role_ids = serializers.PrimaryKeyRelatedField(
        queryset=Job.objects.all(),
        many=True,
        write_only=True,
        source='extra_roles',
        required=False
    )

    class Meta:
        model = Utilisateur
        fields = [
            'id',
            'phone',
            'first_name',
            'password',
            'role',
            'role_id',
            'extra_roles',
            'extra_role_ids',
            'classe',
            'branches',
            'branch_ids',
            'created_at',
            'is_active',
            'is_suspended',
        ]
        extra_kwargs = {
            'password': {'write_only': True, 'required': False, 'allow_null': True},
            'created_at': {'read_only': True},
            'is_active': {'read_only': True},
        }

    def create(self, validated_data):
        branches = validated_data.pop('branches', [])
        extra_roles = validated_data.pop('extra_roles', [])
        password = validated_data.pop('password', None)

        user = Utilisateur(**validated_data)
        if password:
            user.set_password(password)
        user.save()

        if branches:
            user.branches.set(branches)
        if extra_roles is not None:
            user.extra_roles.set(extra_roles)

        return user

    def update(self, instance, validated_data):
        branches = validated_data.pop('branches', None)
        extra_roles = validated_data.pop('extra_roles', None)
        password = validated_data.pop('password', None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)

        if password:
            instance.set_password(password)

        instance.save()

        if branches is not None:
            instance.branches.set(branches)
        if extra_roles is not None:
            instance.extra_roles.set(extra_roles)

        return instance

class BankTransferSerializer(serializers.Serializer):
    """Source: a bank or an account (source_type). Destination: a bank or an account (destination_type)."""
    source_type = serializers.ChoiceField(choices=['bank', 'account'], required=False, default='bank')
    source_bank_id = serializers.IntegerField(required=False, allow_null=True)
    source_account_id = serializers.IntegerField(required=False, allow_null=True)
    destination_type = serializers.ChoiceField(choices=['bank', 'account'], required=False, default='bank')
    destination_bank_id = serializers.IntegerField(required=False, allow_null=True)
    destination_account_id = serializers.IntegerField(required=False, allow_null=True)
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0.01'))
    description = serializers.CharField(required=False, allow_blank=True)

    def validate(self, data):
        from_account = data.get("source_type") == "account"
        if from_account:
            if not data.get("source_account_id"):
                raise serializers.ValidationError("اختر الحساب المصدر")
            source = Account.objects.filter(id=data["source_account_id"]).first()
            if not source:
                raise serializers.ValidationError("الحساب المصدر غير موجود")
        else:
            if not data.get("source_bank_id"):
                raise serializers.ValidationError("اختر البنك المصدر")
            source = BankAccount.objects.filter(id=data["source_bank_id"]).first()
            if not source:
                raise serializers.ValidationError("البنك المصدر غير موجود")
            if not source.is_active:
                raise serializers.ValidationError(f"البنك «{source.bank_name}» معطّل")

        if data.get("destination_type") == "account":
            if not data.get("destination_account_id"):
                raise serializers.ValidationError("اختر الحساب الوجهة")
            if from_account and data["source_account_id"] == data["destination_account_id"]:
                raise serializers.ValidationError("لا يمكن التحويل إلى نفس الحساب")
            if not Account.objects.filter(id=data["destination_account_id"]).exists():
                raise serializers.ValidationError("الحساب الوجهة غير موجود")
        else:
            if not data.get("destination_bank_id"):
                raise serializers.ValidationError("اختر البنك الوجهة")
            if not from_account and data["source_bank_id"] == data["destination_bank_id"]:
                raise serializers.ValidationError("لا يمكن التحويل إلى نفس الحساب")
            dest = BankAccount.objects.filter(id=data["destination_bank_id"]).first()
            if not dest:
                raise serializers.ValidationError("البنك الوجهة غير موجود")
            if not dest.is_active:
                raise serializers.ValidationError(f"البنك «{dest.bank_name}» معطّل")

        # cash check only for banks/funds (accounts are often negative by design)
        if not from_account and source.balance < data["amount"]:
            raise serializers.ValidationError("الرصيد غير كافٍ")

        return data

def active_agent_students(agent):
    """Students that count as 'active' for an agent: enrolled and not suspended."""
    return Etudiant.objects.filter(agent=agent, is_inscrire=1).exclude(etat='suspendu')


class MyTokenObtainPairSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user: Utilisateur):
        token = super().get_token(user)
        # you can add custom claims if you like:
        # token['role'] = user.role
        return token

    def validate(self, attrs):
        # Check if the account belongs to a dismissed employee BEFORE authenticating
        phone = attrs.get('phone') or attrs.get(self.username_field, '')
        if phone:
            # Check via OneToOne link OR by matching phone in Employee table
            dismissed = (
                Employee.objects.filter(user__phone=phone, is_actif=False).exists() or
                Employee.objects.filter(phone=phone, is_actif=False).exists()
            )
            if dismissed:
                raise JWTAuthFailed("لا يمكنك تسجيل الدخول: تم إيقاف حسابك. تواصل مع الإدارة لإعادة التفعيل.")

        try:
            data = super().validate(attrs)
        except JWTAuthFailed:
            raise
        except Exception:
            raise JWTAuthFailed("رقم الهاتف أو كلمة المرور غير صحيحة")

        # Agent mobile app (Flutter) sends app="agent_mobile": only agent accounts with
        # at least one active student may log in there — staff roles are NOT exempt.
        request = self.context.get('request')
        if request is not None and request.data.get('app') == 'agent_mobile':
            agent = getattr(self.user, 'agent_profile', None)
            if agent is None:
                raise serializers.ValidationError("لا يمكنك تسجيل الدخول: هذا الحساب ليس حساب وكيل.")
            if not active_agent_students(agent).exists():
                raise serializers.ValidationError("لا يمكنك تسجيل الدخول: لا يوجد لديك طلاب نشطون.")

        # Block agent login if they have no students or all students are suspended.
        # Skip this check for users who also hold an admin/staff role.
        ADMIN_ROLES = {'admin_g', 'admin', 'supervisor', 'employee', 'teacher'}
        user_role_title = self.user.role.title if self.user.role else None
        extra_role_titles = set(self.user.extra_roles.values_list('title', flat=True))
        all_role_titles = ({user_role_title} if user_role_title else set()) | extra_role_titles
        is_admin_or_staff = bool(all_role_titles & ADMIN_ROLES)

        agent = getattr(self.user, 'agent_profile', None)
        if agent is not None and not is_admin_or_staff:
            students = Etudiant.objects.filter(agent=agent)
            if not students.exists():
                raise serializers.ValidationError(
                    "لا يمكنك تسجيل الدخول: لا يوجد طلاب مسجلون باسمك."
                )
            non_suspended = students.exclude(etat='suspendu')
            if not non_suspended.exists():
                raise serializers.ValidationError(
                    "لا يمكنك تسجيل الدخول: جميع طلابك موقوفون."
                )

        data['user'] = UtilisateurSerializer(self.user).data
        data['user']['agent_profile_id'] = self.user.agent_profile_id
        data['user']['must_change_password'] = self.user.must_change_password

        # Build available_roles list
        role_labels = dict(Job.ROLES)
        available_roles = []
        if self.user.role:
            available_roles.append({
                'id': self.user.role.id,
                'title': self.user.role.title,
                'label': role_labels.get(self.user.role.title, self.user.role.title),
                'type': 'staff',
                'disabled': False,
                'disabled_reason': None,
            })
        for extra in self.user.extra_roles.all():
            if not any(r['title'] == extra.title for r in available_roles):
                available_roles.append({
                    'id': extra.id,
                    'title': extra.title,
                    'label': role_labels.get(extra.title, extra.title),
                    'type': 'agent' if extra.title == 'agent' else 'staff',
                    'disabled': False,
                    'disabled_reason': None,
                })
        # If user has an agent_profile but no agent role listed yet, add it
        if self.user.agent_profile_id and not any(r['title'] == 'agent' for r in available_roles):
            agent_job = Job.objects.filter(title='agent').first()
            available_roles.append({
                'id': agent_job.id if agent_job else None,
                'title': 'agent',
                'label': 'وكيل',
                'type': 'agent',
                'disabled': False,
                'disabled_reason': None,
            })

        # Mark agent role as disabled if agent has no active (non-suspended) students
        agent_profile = getattr(self.user, 'agent_profile', None)
        if agent_profile is not None:
            students = Etudiant.objects.filter(agent=agent_profile)
            if not students.exists():
                disabled_reason = 'لا يوجد طلاب مسجلون باسمك'
            elif not students.exclude(etat='suspendu').exists():
                disabled_reason = 'جميع طلابك موقوفون'
            else:
                disabled_reason = None
            for r in available_roles:
                if r['type'] == 'agent':
                    r['disabled'] = disabled_reason is not None
                    r['disabled_reason'] = disabled_reason

        data['available_roles'] = available_roles
        data['requires_role_selection'] = len(available_roles) > 1
        return data

class AcademicYearSerializer(serializers.ModelSerializer):
    class Meta:
        model  = AcademicYear
        fields = ("id", "year", "name", "start_date", "end_date", "is_active")

class PaiementSerializer(serializers.ModelSerializer):
    agent = AgentSerializer(read_only=True)
    agent_id = serializers.PrimaryKeyRelatedField(
        queryset=Agent.objects.all(), source='agent', write_only=True, required=False
    )
    etudiant = EtudiantSerializer(read_only=True)
    etudiant_id = serializers.PrimaryKeyRelatedField(
        queryset=Etudiant.objects.all(), source='etudiant', write_only=True, required=False
    )
    academic_year = AcademicYearSerializer(read_only=True)
    academic_year_id = serializers.PrimaryKeyRelatedField(
        queryset=AcademicYear.objects.all(), source='academic_year', write_only=True, required=False
    )
    bank = BankAccountSerializer(read_only=True)
    bank_id = serializers.PrimaryKeyRelatedField(
        queryset=BankAccount.objects.all(), source='bank', write_only=True, required=False
    )
    user = UtilisateurSerializer(read_only=True)
    user_id = serializers.PrimaryKeyRelatedField(
        queryset=Utilisateur.objects.all(), source='user', write_only=True, required=False
    )

    class Meta:
        model = Paiement
        fields = '__all__'

class UnpaidMonthSerializer(serializers.Serializer):
    academic_year = serializers.CharField()
    month = serializers.IntegerField()
    month_name_ar = serializers.CharField()
    due_amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    paid_amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    remaining_amount = serializers.DecimalField(max_digits=10, decimal_places=2)

class SuspensionSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student.full_name', read_only=True)
    student_code = serializers.CharField(source='student.code', read_only=True)
    created_by_name = serializers.CharField(source='created_by.get_full_name', read_only=True)
    
    class Meta:
        model = Suspension
        fields = [
            'id',
            'student',
            'student_name',
            'student_code',
            'reason',
            'suspend_date',
            'created_at',
            'created_by',
            'created_by_name',
            'total_unpaid',
            'unpaid_months_data',
            'monthly_fee',
            'status',
            'reactivation_date',
            'reactivation_reason',
            'notes',
        ]
        read_only_fields = ['created_at', 'created_by']

class ReactivateSuspensionSerializer(serializers.Serializer):
    reactivation_reason = serializers.CharField(required=False, allow_blank=True)

class CompetitionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Competition
        fields = '__all__'

class TasfiyaSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tasfiya
        fields = '__all__'

class CompetitionLevelSerializer(serializers.ModelSerializer):
    competition_name = serializers.CharField(source='competition.title', read_only=True)
    class Meta:
        model = CompetitionLevel
        fields = ['id', 'competition', 'competition_name', 'name', 'description']

class JugeSerializer(serializers.ModelSerializer):
    last_name = serializers.CharField(source='user.first_name', read_only=True)
    class Meta:
        model = Juge
        fields = ['id', 'created_at', 'competition', 'user', 'last_name']

class ParticipantSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='etudiant.student_name', read_only=True)

    class Meta:
        model = Participant
        fields = ['id', 'competition', 'level', 'student_name']

class ParticipantAutoSerializer(serializers.ModelSerializer):
    student_id = serializers.CharField(source='etudiant.id')
    student_name = serializers.CharField(source='etudiant.student_name')
    phone = serializers.CharField(source='etudiant.phone', allow_null=True)
    agent_phone = serializers.CharField(source='etudiant.agent.phone', allow_null=True)
    agent_name = serializers.CharField(source='etudiant.agent.agent_name', allow_null=True)
    agent_phone = serializers.CharField(source='etudiant.agent.phone', allow_null=True)
    brach_name = serializers.CharField(source='etudiant.branche.nom', allow_null=True)
    class_name = serializers.CharField(source='etudiant.classe.nom', allow_null=True)
    level_name = serializers.CharField(source='level.name', allow_null=True)
    last_ahzab = serializers.SerializerMethodField()

    class Meta:
        model = Participant
        fields = [
            'id',
            'student_id',
            'student_name',
            'phone',
            'brach_name',
            'class_name',
            'agent_phone',
            'agent_name',
            'agent_phone',
            'level',
            'level_name',
            'last_ahzab'
        ]
    
    def get_last_ahzab(self, obj):
        last_report = MonthlyReport.objects.filter(student=obj.etudiant).order_by('-created_at').first()
        return last_report.ahzab if last_report else 1

class EvaluationSerializer(serializers.ModelSerializer):
    total_score = serializers.SerializerMethodField()
    juge_name = serializers.CharField(source='juge.user.first_name', read_only=True)

    class Meta:
        model = Evaluation
        fields = [
            'id',
            'participant',
            'juge',
            'juge_name',
            'tasfiya',
            'personality',
            'voice',
            'performance',
            'memorization',
            'total_score',
            'created_at'
        ]
        read_only_fields = ['juge']

    def get_total_score(self, obj):
        return obj.total_score()

    def validate(self, data):
        request = self.context.get('request')

        if not request or not request.user.is_authenticated:
            raise serializers.ValidationError("User must be authenticated.")

        # ✅ في حالة PATCH نأخذ القيم من instance إذا لم تكن موجودة
        participant = data.get('participant', getattr(self.instance, 'participant', None))
        tasfiya = data.get('tasfiya', getattr(self.instance, 'tasfiya', None))

        if not participant or not tasfiya:
            return data  # PATCH جزئي بدون مشاكل

        # فقط عند الإنشاء نطبق منطق المنع
        if self.instance is None:  # يعني POST
            try:
                juge = Juge.objects.get(
                    user=request.user,
                    competition=participant.competition
                )
                data['juge'] = juge

            except Juge.DoesNotExist:
                raise serializers.ValidationError(
                    "Connected user is not a juge for this competition."
                )

            # منع تكرار نفس القاضي
            if Evaluation.objects.filter(
                participant=participant,
                tasfiya=tasfiya,
                juge=data['juge']
            ).exists():
                raise serializers.ValidationError(
                    {"__all__": "هذا القاضي قام بتقييم الطالب مسبقاً"}
                )

            # منع أكثر من 3 تقييمات
            count = Evaluation.objects.filter(
                participant=participant,
                tasfiya=tasfiya
            ).count()

            if count >= 3:
                raise serializers.ValidationError(
                    {"__all__": "تم تقييم هذا الطالب من قبل 3 قضاة بالفعل"}
                )

        return data

class EtudiantCertifiedSerializer(serializers.ModelSerializer):
    class Meta:
        model = EtudiantCertified
        fields = '__all__'

class AttestationSerializer(serializers.ModelSerializer):
    display_name = serializers.SerializerMethodField()

    class Meta:
        model = Attestation
        fields = '__all__'

    def get_display_name(self, obj):
        if obj.etudiant:
            return obj.etudiant.student_name
        return obj.student_name or None


class ExitCertificateSerializer(serializers.ModelSerializer):
    student_name  = serializers.CharField(source='student.student_name', read_only=True)
    classe_nom    = serializers.CharField(source='student.classe.nom',   read_only=True)
    branche_nom   = serializers.CharField(source='student.branche.nom',  read_only=True)

    class Meta:
        model  = ExitCertificate
        fields = [
            'id', 'student', 'student_name', 'classe_nom', 'branche_nom',
            'status', 'level', 'notes', 'date', 'created_at', 'updated_at'
        ]


class DeliveryPeriodSerializer(serializers.ModelSerializer):
    academic_year_name = serializers.CharField(source='academic_year.year', read_only=True)

    class Meta:
        model = DeliveryPeriod
        fields = ['id', 'name', 'academic_year', 'academic_year_name', 'start_date', 'end_date', 'created_at']
        read_only_fields = ['id', 'created_at']


class DeliveryReceiptSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student.student_name', read_only=True)
    student_etat = serializers.CharField(source='student.etat', read_only=True)
    period_name  = serializers.CharField(source='period.name', read_only=True)

    class Meta:
        model = DeliveryReceipt
        fields = [
            'id', 'student', 'student_name', 'student_etat', 'classe', 'academic_year',
            'period', 'period_name', 'reception_date', 'delivery_date',
            'result', 'notes', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class TehejiReportSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student.student_name', read_only=True)
    student_etat = serializers.CharField(source='student.etat', read_only=True)

    class Meta:
        model = TehejiReport
        fields = '__all__'
