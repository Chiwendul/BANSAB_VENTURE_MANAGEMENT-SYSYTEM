"""Behavioural tests against the actual shared business services."""

from copy import deepcopy
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bansab.auth import ITERATIONS
from bansab.errors import (AuthenticationError, BelowCostConfirmationRequired,
                           ConflictError, DataError, PermissionDenied,
                           PersistenceError, ValidationError)
from bansab.models import Phone, validate_state
from bansab.services import AppService, LOGIN_FAILURE

ADMIN_PASSWORD = 'Fictional manager passphrase 42'
TEMP_PASSWORD = 'Fictional temporary passphrase 17'
STAFF_PASSWORD = 'Fictional chosen passphrase 23'


def fields(imei='000000000000001', cost='100.00', price='150.00', **overrides):
    values = dict(imei=imei, brand='Demo', model='Alpha', storage='128GB',
                  colour='Navy', purchase_price=cost, selling_price=price, notes='')
    values.update(overrides)
    return values


class ServiceCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'state.json'
        self.now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
        self.tick = 100.0
        self.app = AppService(self.path, clock=lambda: self.now, monotonic=lambda: self.tick)
        self.app.setup_admin('manager', ADMIN_PASSWORD, 'Fictional Manager')
        self.admin = self.app.login('manager', ADMIN_PASSWORD)

    def tearDown(self):
        self.app.close()
        self.temp.cleanup()

    def staff(self, name='salesone'):
        user = self.app.create_salesperson(self.admin, name, TEMP_PASSWORD, 'Fictional Salesperson')
        session = self.app.login(name, TEMP_PASSWORD)
        self.app.change_password(session, TEMP_PASSWORD, STAFF_PASSWORD)
        return user, session

    def add(self, **kwargs):
        return self.app.add_phone(self.admin, fields(**kwargs))

    def sell(self, phone, session=None):
        session = session or self.admin
        quote = self.app.prepare_sale(session, phone['id'])
        return self.app.complete_sale(session, quote['confirmation_token'], confirmed=True)

    def state(self):
        return json.loads(self.path.read_text(encoding='utf-8'))


class AuthenticationTests(ServiceCase):
    def test_first_setup_only_and_safe_user_projection(self):
        self.assertFalse(self.app.needs_setup)
        with self.assertRaises(PermissionDenied):
            self.app.setup_admin('second', ADMIN_PASSWORD, 'Second Admin')
        user = self.app.current_user(self.admin)
        self.assertEqual(set(user), {'id','username','full_name','role','active','must_change_password'})
        self.assertEqual(user['role'], 'Administrator')

    def test_hash_metadata_random_salt_and_no_plaintext(self):
        other = self.app.create_salesperson(self.admin, 'seller', ADMIN_PASSWORD, 'Seller')
        state = self.state()
        self.assertNotIn(ADMIN_PASSWORD, self.path.read_text())
        a, b = state['users']
        self.assertNotEqual(a['password']['salt'], b['password']['salt'])
        self.assertNotEqual(a['password']['hash'], b['password']['hash'])
        self.assertEqual(a['password']['algorithm'], 'pbkdf2_hmac_sha256')
        self.assertGreaterEqual(a['password']['iterations'], 600000)
        self.assertNotIn('password', other)

    def test_correct_incorrect_and_unknown_login_generic_error(self):
        self.assertEqual(self.app.current_user(self.app.login('MANAGER', ADMIN_PASSWORD))['username'], 'manager')
        for name, password in [('manager','wrong'),('unknown',ADMIN_PASSWORD)]:
            with self.assertRaises(AuthenticationError) as result:
                self.app.login(name,password)
            self.assertEqual(str(result.exception), LOGIN_FAILURE)

    def test_retry_cooldown_and_expiry(self):
        for _ in range(3):
            with self.assertRaises(AuthenticationError): self.app.login('manager','wrong')
        with self.assertRaises(AuthenticationError): self.app.login('manager',ADMIN_PASSWORD)
        self.tick += 4.99
        with self.assertRaises(AuthenticationError): self.app.login('manager',ADMIN_PASSWORD)
        self.tick += 0.02
        self.assertTrue(self.app.login('manager',ADMIN_PASSWORD))

    def test_long_password_and_spaces_preserved(self):
        password = '  '+'long passphrase '*40+'  '
        self.app.change_password(self.admin,ADMIN_PASSWORD,password)
        self.app.logout(self.admin)
        with self.assertRaises(AuthenticationError): self.app.login('manager',password.strip())
        self.admin = self.app.login('manager',password)
        with self.assertRaises(ValidationError):
            self.app.change_password(self.admin,password,'x'*1025)

    def test_password_policy_rejects_short_and_blank(self):
        for password in ('short',' '*12,''):
            with self.subTest(password_length=len(password)), self.assertRaises(ValidationError):
                self.app.create_salesperson(self.admin,'sales',password,'Sales')
        self.assertEqual(len(self.app.list_users(self.admin)),1)

    def test_malformed_unicode_credentials_fail_safely(self):
        malformed = 'otherwise valid passphrase ' + chr(0xD800)
        with self.assertRaises(ValidationError):
            self.app.create_salesperson(self.admin,'seller',malformed,'Seller')
        for name in ('manager','unknown'):
            with self.assertRaises(AuthenticationError) as result:
                self.app.login(name,malformed)
            self.assertEqual(str(result.exception),LOGIN_FAILURE)

    def test_password_change_invalidates_other_sessions_and_old_password(self):
        other = self.app.login('manager',ADMIN_PASSWORD)
        self.app.change_password(self.admin,ADMIN_PASSWORD,'New fictional admin passphrase')
        with self.assertRaises(AuthenticationError): self.app.current_user(other)
        with self.assertRaises(AuthenticationError): self.app.login('manager',ADMIN_PASSWORD)
        self.assertEqual(self.app.current_user(self.admin)['username'],'manager')

    def test_reset_forces_change_and_invalidates_previous_session(self):
        user,staff = self.staff()
        self.app.reset_salesperson_password(self.admin,user['id'],'Another temporary passphrase')
        with self.assertRaises(AuthenticationError): self.app.list_phones(staff)
        reset = self.app.login(user['username'],'Another temporary passphrase')
        self.assertTrue(self.app.current_user(reset)['must_change_password'])
        with self.assertRaises(PermissionDenied): self.app.dashboard(reset)
        with self.assertRaises(ValidationError):
            self.app.change_password(reset,'Another temporary passphrase','Another temporary passphrase')
        self.app.change_password(reset,'Another temporary passphrase','Finally changed passphrase')
        self.assertFalse(self.app.current_user(reset)['must_change_password'])
        self.assertEqual(self.app.dashboard(reset)['available_stock'],0)

    def test_disable_blocks_existing_session_and_login_reactivation_preserves_id(self):
        user,staff = self.staff()
        self.app.set_user_active(self.admin,user['id'],False)
        with self.assertRaises(AuthenticationError): self.app.list_phones(staff)
        with self.assertRaises(AuthenticationError) as result: self.app.login(user['username'],STAFF_PASSWORD)
        self.assertEqual(str(result.exception), LOGIN_FAILURE)
        active = self.app.set_user_active(self.admin,user['id'],True)
        self.assertEqual(active['id'],user['id'])
        self.assertTrue(self.app.login(user['username'],STAFF_PASSWORD))
        with self.assertRaises(AuthenticationError): self.app.list_phones(staff)

    def test_last_administrator_cannot_be_disabled(self):
        me=self.app.current_user(self.admin)
        with self.assertRaises(PermissionDenied): self.app.set_user_active(self.admin,me['id'],False)
        self.assertTrue(self.app.current_user(self.admin)['active'])

    def test_logout_invalidates_session_and_pending_confirmation(self):
        phone = self.add()
        quote = self.app.prepare_sale(self.admin,phone['id'])
        self.app.logout(self.admin)
        with self.assertRaises(AuthenticationError): self.app.list_phones(self.admin)
        with self.assertRaises(AuthenticationError): self.app.complete_sale(self.admin,quote['confirmation_token'],confirmed=True)
        self.admin=self.app.login('manager',ADMIN_PASSWORD)
        with self.assertRaises(ConflictError): self.app.complete_sale(self.admin,quote['confirmation_token'],confirmed=True)
        self.assertEqual(self.app.get_phone(self.admin,phone['imei'])['status'],'Available')

    def test_persisted_account_tampering_denies_further_operations(self):
        state=self.state()
        state['users'][0]['active']=False
        self.path.write_text(json.dumps(state),encoding='utf-8')
        with self.assertRaises(PersistenceError): self.app.list_phones(self.admin)


class PermissionTests(ServiceCase):
    def test_direct_salesperson_calls_cannot_mutate_inventory_manage_accounts_or_settings(self):
        user,staff = self.staff()
        phone=self.add()
        attempts=[lambda:self.app.add_phone(staff,fields(imei='000000000000002')),
                  lambda:self.app.edit_phone(staff,phone['id'],{'selling_price':'1'}),
                  lambda:self.app.delete_phone(staff,phone['id'],confirmed=True),
                  lambda:self.app.list_users(staff),
                  lambda:self.app.create_salesperson(staff,'newstaff',TEMP_PASSWORD,'Other'),
                  lambda:self.app.set_user_active(staff,user['id'],False),
                  lambda:self.app.reset_salesperson_password(staff,user['id'],TEMP_PASSWORD),
                  lambda:self.app.get_settings(staff),
                  lambda:self.app.update_settings(staff,business_timezone='+00:00',low_stock_threshold=1),
                  lambda:self.app.create_backup(staff),
                  lambda:self.app.list_backups(staff),
                  lambda:self.app.validate_backup(staff,self.path),
                  lambda:self.app.preview_migration(staff,'missing.json'),
                  lambda:self.app.apply_migration(staff,'missing.json','f'*64,confirmed=True)]
        before=self.path.read_bytes()
        for attempt in attempts:
            with self.subTest(operation=attempt), self.assertRaises(PermissionDenied): attempt()
        self.assertEqual(self.path.read_bytes(),before)

    def test_salesperson_safe_sold_list_and_own_financial_scope(self):
        user,staff=self.staff()
        self.sell(self.add(imei='000000000000001',cost='100',price='130'))
        mine=self.sell(self.add(imei='000000000000002',cost='200',price='230'),staff)
        available=self.add(imei='000000000000003')
        for record in self.app.list_phones(staff):
            self.assertNotIn('purchase_price',record)
            self.assertNotIn('gross_profit',record)
        sold=self.app.list_phones(staff,status='Sold')
        self.assertEqual(len(sold),2)
        self.assertEqual(set(sold[0]), {'id','imei','brand','model','storage','colour','status','sold_at'})
        history=self.app.sales_history(staff)
        self.assertEqual([s['id'] for s in history],[mine['id']])
        self.assertNotIn('purchase_price',history[0])
        report=self.app.report(staff,'daily','2026-11-30')
        self.assertEqual(report['sales_revenue'],Decimal('230.00'))
        self.assertNotIn('gross_profit',report)
        self.assertNotIn('cost_of_phones_sold',report)
        self.assertEqual(self.app.dashboard(staff)['sold_phones'],1)
        self.assertEqual(self.app.dashboard(staff)['available_phones'],1)
        for query in ('100.00','200.00',self.app.current_user(self.admin)['id']):
            self.assertEqual(self.app.list_phones(staff,query),[])

    def test_no_yearly_or_other_seller_history_for_salesperson(self):
        user,staff=self.staff()
        other=self.app.current_user(self.admin)['id']
        with self.assertRaises(PermissionDenied):self.app.report(staff,'yearly','2026')
        with self.assertRaises(PermissionDenied):self.app.report(staff,'monthly','2026-11',seller_id=other)
        with self.assertRaises(PermissionDenied):self.app.sales_history(staff,seller_id=other)
        self.assertEqual(self.app.sales_history(staff,seller_id=user['id']),[])

    def test_all_business_operations_reject_fabricated_session(self):
        for call in (lambda:self.app.list_phones('forged'),lambda:self.app.dashboard('forged'),
                     lambda:self.app.add_phone('forged',fields()),lambda:self.app.list_users('forged')):
            with self.assertRaises(AuthenticationError):call()


class PhoneAndSaleTests(ServiceCase):
    def test_imei_format_leading_zero_and_uniqueness_across_statuses(self):
        p=self.add()
        self.assertEqual(p['imei'],'000000000000001')
        for identifier in ('123','١٢٣٤٥٦٧٨٩٠١٢٣٤٥','12345678901234a',123456789012345,' 000000000000001'):
            with self.subTest(identifier=identifier),self.assertRaises(ValidationError):self.add(imei=identifier)
        self.sell(p)
        with self.assertRaises(ValidationError):self.add()
        self.app.close()
        self.app=AppService(self.path)
        self.admin=self.app.login('manager',ADMIN_PASSWORD)
        self.assertEqual(self.app.get_phone(self.admin,'000000000000001')['imei'],'000000000000001')

    def test_money_invalids_and_required_fields(self):
        for amount in ('NaN','Infinity','-1','0','1.001','1000000000.00',float('nan'),True,Decimal('NaN'),Decimal('Infinity')):
            for field in ('purchase_price','selling_price'):
                values=fields(); values[field]=amount
                with self.subTest(field=field,amount=amount),self.assertRaises(ValidationError):self.app.add_phone(self.admin,values)
        for field in ('brand','model','storage','colour'):
            values=fields();values[field]='   '
            with self.subTest(field=field),self.assertRaises(ValidationError):self.app.add_phone(self.admin,values)
        self.assertEqual(self.app.list_phones(self.admin),[])

    def test_trimmed_fields_length_limit_and_immutable_id(self):
        p=self.add(brand=' Demo ',model=' Alpha ')
        edited=self.app.edit_phone(self.admin,p['id'],{'imei':'000000000000002','model':'Beta'})
        self.assertEqual(edited['id'],p['id'])
        self.assertEqual(edited['brand'],'Demo')
        for change in ({'id':'f'*32},{'status':'Sold'},{'quantity':2},{'sku':'NEW'},{'brand':'x'*81}):
            with self.assertRaises(ValidationError):self.app.edit_phone(self.admin,p['id'],change)

    def test_below_cost_requires_explicit_confirmation_on_add_and_edit(self):
        with self.assertRaises(BelowCostConfirmationRequired):self.add(cost='100',price='80')
        p=self.app.add_phone(self.admin,fields(cost='100',price='80'),allow_below_cost=True)
        with self.assertRaises(BelowCostConfirmationRequired):self.app.edit_phone(self.admin,p['id'],{'selling_price':'70'})
        self.app.edit_phone(self.admin,p['id'],{'selling_price':'70'},allow_below_cost=True)
        sale=self.sell(p)
        self.assertEqual(sale['gross_profit'],Decimal('-30.00'))

    def test_delete_requires_confirmation_and_sold_protection(self):
        p=self.add()
        self.assertFalse(self.app.delete_phone(self.admin,p['id']))
        self.assertTrue(self.app.delete_phone(self.admin,p['id'],confirmed=True))
        q=self.add(imei='000000000000002')
        self.sell(q)
        with self.assertRaises(PermissionDenied):self.app.delete_phone(self.admin,q['id'],confirmed=True)
        with self.assertRaises(PermissionDenied):self.app.edit_phone(self.admin,q['id'],{'selling_price':'200'})

    def test_sale_commits_exactly_one_record_and_transition(self):
        p=self.add()
        sale=self.sell(p)
        state=self.state()
        self.assertEqual(len(state['sales']),1)
        self.assertEqual(state['phones'][0]['status'],'Sold')
        self.assertEqual(state['sales'][0]['phone_id'],p['id'])
        self.assertEqual(sale['seller_username'],'manager')
        self.assertEqual(sale['selling_price'],Decimal('150.00'))
        self.assertTrue(sale['sold_at'].endswith('+00:00'))
        self.assertEqual(len(self.app.sales_history(self.admin)),1)

    def test_cancellation_repeated_submission_and_double_sale(self):
        p=self.add()
        first=self.app.prepare_sale(self.admin,p['id'])
        before=self.path.read_bytes()
        self.assertIsNone(self.app.complete_sale(self.admin,first['confirmation_token'],confirmed=False))
        self.assertEqual(self.path.read_bytes(),before)
        second=self.app.prepare_sale(self.admin,p['id'])
        third=self.app.prepare_sale(self.admin,p['id'])
        self.app.complete_sale(self.admin,second['confirmation_token'],confirmed=True)
        for token in (second['confirmation_token'],third['confirmation_token']):
            with self.assertRaises(ConflictError):self.app.complete_sale(self.admin,token,confirmed=True)
        with self.assertRaises(ConflictError):self.app.prepare_sale(self.admin,p['id'])
        self.assertEqual(len(self.state()['sales']),1)

    def test_price_change_requires_new_confirmation(self):
        p=self.add()
        quote=self.app.prepare_sale(self.admin,p['id'])
        self.app.edit_phone(self.admin,p['id'],{'selling_price':'180'})
        with self.assertRaises(ConflictError):self.app.complete_sale(self.admin,quote['confirmation_token'],confirmed=True)
        self.assertEqual(self.app.get_phone(self.admin,p['imei'])['status'],'Available')
        sale=self.sell(p)
        self.assertEqual(sale['selling_price'],Decimal('180.00'))

    def test_failed_save_keeps_live_memory_and_disk_available_then_safe_retry(self):
        p=self.add();quote=self.app.prepare_sale(self.admin,p['id']);before=self.path.read_bytes()
        import os
        actual=os.replace
        def fail_live(source,destination):
            if Path(destination).resolve() == self.path.resolve():
                raise OSError('simulated disk failure')
            return actual(source,destination)
        with patch('bansab.storage.os.replace',side_effect=fail_live):
            with self.assertRaises(PersistenceError):self.app.complete_sale(self.admin,quote['confirmation_token'],confirmed=True)
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(self.app.get_phone(self.admin,p['imei'])['status'],'Available')
        self.assertEqual(self.app.sales_history(self.admin),[])
        self.app.complete_sale(self.admin,quote['confirmation_token'],confirmed=True)
        self.assertEqual(len(self.app.sales_history(self.admin)),1)

    def test_sale_token_bound_to_session_and_expires(self):
        p=self.add(); _,staff=self.staff()
        quote=self.app.prepare_sale(self.admin,p['id'])
        with self.assertRaises(PermissionDenied):self.app.complete_sale(staff,quote['confirmation_token'],confirmed=True)
        self.tick+=601
        with self.assertRaises(ConflictError):self.app.complete_sale(self.admin,quote['confirmation_token'],confirmed=True)
        self.assertEqual(self.app.get_phone(self.admin,p['imei'])['status'],'Available')

    def test_attribution_and_snapshots_remain_after_disable_and_other_edits(self):
        user,staff=self.staff()
        p=self.add(cost='105.25',price='160.50')
        sale=self.sell(p,staff)
        other=self.add(imei='000000000000002',cost='200',price='250')
        self.app.edit_phone(self.admin,other['id'],{'selling_price':'270'})
        self.app.set_user_active(self.admin,user['id'],False)
        self.assertEqual(self.app.sales_history(self.admin)[0],sale if 'purchase_price' in sale else {**sale,'purchase_price':Decimal('105.25'),'gross_profit':Decimal('55.25')})
        self.assertEqual(self.app.sales_history(self.admin)[0]['seller_id'],user['id'])
        self.assertEqual(self.app.report(self.admin,'monthly','2026-11')['gross_profit'],Decimal('55.25'))

    def test_stock_groups_include_depleted_history_and_configurable_threshold(self):
        p=self.add();self.sell(p)
        self.add(imei='000000000000002',model='Beta')
        groups=self.app.stock_groups(self.admin)
        self.assertEqual([(g['model'],g['available'],g['sold'],g['low_stock']) for g in groups],[('Alpha',0,1,True),('Beta',1,0,True)])
        self.app.update_settings(self.admin,business_timezone='+01:00',low_stock_threshold=0)
        groups=self.app.stock_groups(self.admin)
        self.assertTrue(groups[0]['low_stock']);self.assertFalse(groups[1]['low_stock'])


class ReportingTests(ServiceCase):
    def test_independent_totals_admin_filter_and_negative_profit(self):
        user,staff=self.staff()
        self.sell(self.add(imei='000000000000001',cost='100.10',price='150.25'))
        self.sell(self.add(imei='000000000000002',cost='200.20',price='260.10'),staff)
        loss=self.app.add_phone(self.admin,fields(imei='000000000000003',cost='90.00',price='70.00'),allow_below_cost=True)
        self.sell(loss,staff)
        report=self.app.report(self.admin,'monthly','2026-11')
        self.assertEqual(report['phones_sold'],3)
        self.assertEqual(report['sales_revenue'],Decimal('480.35'))
        self.assertEqual(report['cost_of_phones_sold'],Decimal('390.30'))
        self.assertEqual(report['gross_profit'],Decimal('90.05'))
        scoped=self.app.report(self.admin,'monthly','2026-11',seller_id=user['id'])
        self.assertEqual(scoped['sales_revenue'],Decimal('330.10'))
        self.assertEqual(scoped['gross_profit'],Decimal('39.90'))
        self.assertEqual(report['timezone'],'UTC+01:00')

    def test_empty_period_zeros_and_clear_scope(self):
        self.add()
        report=self.app.report(self.admin,'daily','2026-11-30')
        self.assertEqual(report['phones_sold'],0)
        for field in ('sales_revenue','cost_of_phones_sold','gross_profit'):
            self.assertEqual(report[field],Decimal('0.00'))
        self.assertEqual(report['available_stock'],1)
        self.assertEqual(report['scope'],'All store sales')
        self.assertIn('No sales',report['message'])

    def test_midnight_month_end_and_year_end_in_business_timezone(self):
        self.now=datetime(2025,12,1,tzinfo=timezone.utc)
        phones=[self.add(imei=f'{i:015d}') for i in range(1,5)]
        moments=[datetime(2025,12,31,22,59,59,tzinfo=timezone.utc),
                 datetime(2025,12,31,23,0,0,tzinfo=timezone.utc),
                 datetime(2026,1,31,22,59,59,tzinfo=timezone.utc),
                 datetime(2026,1,31,23,0,0,tzinfo=timezone.utc)]
        for phone,moment in zip(phones,moments):self.now=moment;self.sell(phone)
        for period,value,count in [('daily','2025-12-31',1),('daily','2026-01-01',1),
                                   ('monthly','2025-12',1),('monthly','2026-01',2),
                                   ('monthly','2026-02',1),('yearly','2025',1),('yearly','2026',3)]:
            with self.subTest(period=period,value=value):
                self.assertEqual(self.app.report(self.admin,period,value)['phones_sold'],count)
        self.assertEqual(self.app.business_today(self.admin),'2026-02-01')

    def test_persisted_timezone_changes_boundaries_without_changing_utc_history(self):
        self.now=datetime(2026,11,30,23,30,tzinfo=timezone.utc)
        sale=self.sell(self.add())
        self.assertEqual(self.app.report(self.admin,'daily','2026-12-01')['phones_sold'],1)
        self.app.update_settings(self.admin,business_timezone='+00:00',low_stock_threshold=2)
        self.assertEqual(self.app.report(self.admin,'daily','2026-11-30')['phones_sold'],1)
        self.assertEqual(self.app.sales_history(self.admin)[0]['sold_at'],sale['sold_at'])
        self.app.close();self.app=AppService(self.path);self.admin=self.app.login('manager',ADMIN_PASSWORD)
        self.assertEqual(self.app.get_settings(self.admin)['business_timezone'],'+00:00')

    def test_invalid_periods_and_timezones_rejected(self):
        for period,value in [('daily','2026-02-30'),('monthly','2026-13'),('yearly','9999'),('weekly','2026')]:
            with self.subTest(period=period,value=value),self.assertRaises(ValidationError):self.app.report(self.admin,period,value)
        for offset in ('local','+24:00','+14:30','+01:99'):
            with self.assertRaises(ValidationError):self.app.update_settings(self.admin,business_timezone=offset,low_stock_threshold=2)


if __name__=='__main__':unittest.main()
