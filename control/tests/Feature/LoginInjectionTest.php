<?php

namespace Tests\Feature;

use App\Enums\Role;
use App\Models\User;
use Filament\Pages\Auth\Login;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Livewire\Livewire;
use Tests\TestCase;

/**
 * Ô đăng nhập phải an toàn trước SQL injection: dữ liệu nhập chỉ đi qua truy vấn tham số hóa (Eloquent/PDO).
 * Test gửi các chuỗi tấn công kinh điển và kiểm tra không ai vào được, bảng người dùng còn nguyên, và bị giới hạn số lần thử.
 */
class LoginInjectionTest extends TestCase
{
    use RefreshDatabase;

    public static function payloads(): array
    {
        return [
            "' OR '1'='1" => ["' OR '1'='1"],
            "' OR 1=1 --" => ["admin@gateway.test' OR 1=1 --"],
            "') OR ('1'='1" => ["') OR ('1'='1"],
            "union select" => ["x' UNION SELECT 1,'a','admin@gateway.test','p',null,null,null --"],
            "drop table" => ["'; DROP TABLE users; --"],
            "boolean mật khẩu" => ["admin@gateway.test"],
        ];
    }

    /** @dataProvider payloads */
    public function test_chuoi_tan_cong_khong_dang_nhap_duoc_va_bang_users_con_nguyen(string $email): void
    {
        User::factory()->create(['email' => 'admin@gateway.test', 'role' => Role::Admin, 'password' => Hash::make('Mat-khau-that-12345')]);

        Livewire::test(Login::class)
            ->set('data.email', $email)
            ->set('data.password', "' OR '1'='1")
            ->call('authenticate');

        $this->assertGuest();
        $this->assertSame(1, User::count(), 'bảng users phải còn nguyên');
    }

    public function test_dung_email_nhung_mat_khau_la_chuoi_tan_cong_van_bi_tu_choi(): void
    {
        User::factory()->create(['email' => 'admin@gateway.test', 'role' => Role::Admin, 'password' => Hash::make('Mat-khau-that-12345')]);

        Livewire::test(Login::class)
            ->set('data.email', 'admin@gateway.test')
            ->set('data.password', "' OR '1'='1' --")
            ->call('authenticate');

        $this->assertGuest();
    }

    public function test_dang_nhap_dung_van_hoat_dong(): void
    {
        User::factory()->create(['email' => 'admin@gateway.test', 'role' => Role::Admin, 'password' => Hash::make('Mat-khau-that-12345')]);

        Livewire::test(Login::class)
            ->set('data.email', 'admin@gateway.test')
            ->set('data.password', 'Mat-khau-that-12345')
            ->call('authenticate');

        $this->assertAuthenticated();
    }

    public function test_thu_sai_nhieu_lan_bi_gioi_han_toc_do(): void
    {
        User::factory()->create(['email' => 'admin@gateway.test', 'role' => Role::Admin, 'password' => Hash::make('Mat-khau-that-12345')]);

        $c = Livewire::test(Login::class)->set('data.email', 'admin@gateway.test')->set('data.password', 'sai');
        for ($i = 0; $i < 5; $i++) {
            $c->call('authenticate');
        }
        $c->call('authenticate')->assertNotified();   // lần thứ 6: thông báo "thử quá nhiều lần"
        $this->assertGuest();
    }
}
