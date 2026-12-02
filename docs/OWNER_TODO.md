# Tolga'nın yapacakları

Kod tarafını Claude yapıyor; aşağıdakiler senin kararın, hesabın veya sunucun gerektiriyor.
Bir madde bitince `[x]` yap. Son güncelleme: 2026-12-02.

## 1. Hemen (para ve canlı sistem)

- [ ] **Roleplay bakiyesini yükle.** Son görülen bakiye çok düşüktü ($0.38). Bitince tüm sohbetler durur.
- [x] PR #59 (varsayılan olarak giyinik fotoğraf) merge edildi.
- [x] PR #66 (karakter deep link: `/start char_<slug>`) merge edildi.
- [ ] **VPS'e son main'i deploy et** (#59 ve #66 için). Sonra canlıda dene: `https://t.me/Peligrosam_bot?start=char_defne` (yeni kullanıcı: önce isim sorusu, cevaptan sonra Defne'nin selamı; mevcut kullanıcı: sohbet geçmişiyle devam, selam yok).
- [ ] **PR #60'ı incele ve merge et** (fiyatlar: foto 50, mesaj 1 kredi, grup mesajı karakter başına 1; 4 isimli paket; maliyet raporu).
- [ ] **VPS `.env` dosyasını güncelle.** `.env` değerleri kod varsayılanlarını ezer; merge tek başına fiyatı değiştirmez:
  ```
  IMAGE_COST=50
  ART_COST=50
  MESSAGE_COST=1
  CREDIT_PACKS=starter:600:250,pro:1300:500,premium:2900:1000,diamond:7500:2500
  XAVIRA_MODEL=realistic-v2
  XAVIRA_USD_BY_MODEL=realistic-v2:0.0727
  STAR_NET_USD=0.013
  ```
  Sonra botu yeniden başlat.
- [ ] **`CREDITS_ENABLED` prod'da açık mı?** Kapalıysa kimseden kredi düşülmez, paketler görünmez. Açmadan önce fiyatları ve paketleri gözden geçir.

## 2. Bana vermen gereken bilgiler

- [ ] **Roleplay maliyeti ($/mesaj):** kısa ve uzun cevap için ayrı. Bakiye (`X-Balance-USD`) 20-30 mesaj sonra ne kadar düştü? Mesaj fiyatını bununla "maliyetin 2 katı" yapacağım ve paket kredilerini buna göre yeniden hesaplayacağım.
- [ ] **Hafıza çıkarma, özet ve sahne yazarı çağrılarının maliyeti** (varsa ayrı fiyat). Mesaj maliyetine eklenmeli.
- [ ] **Star'ın gerçek net değeri.** İlk gerçek ödemeden sonra Telegram'daki gelirine bak, 1⭐ kaç dolar oluyor? Kodda $0.013 varsayıyoruz, resmi bir kaynağa dayanmıyor.
- [ ] **Üyelik tasarımı:** Pro/Premium/Diamond aylık kredi mi versin, yoksa sadece limit mi? (Şu an paketler tek seferlik kredi.)
- [ ] **Deneme kredisi (`TRIAL_CREDITS`)** şu an 10 = 2 mesaj. Kaç olsun?
- [ ] **Grup kurma fiyatı:** `GROUP_CREATE_COST=50` (grup mesajı artık gruptaki karakter sayısı kadar kredi, ayrı ayar yok). 50 uygun mu?

## 3. Sıradaki PR'lar için onay

- [ ] **Token/AI kullanım kaydı** (hangi çağrı, ne kadar token, kim için; mesaj metni tutulmaz). Onay ver, "devam" yaz.
- [ ] **Web API iskeleti (Faz 1)** (`docs/BACKEND_TECHNICAL_SPEC.md`). Önce PR #60 merge edilsin; sonra token kaydı mı, API mi önce, karar ver.
- [ ] **Yıldızla tek seferlik ödeme** (kredisi yoksa foto için 100⭐, mesaj için 10⭐, kredi yüklemeden). Plan hazırlanacak. Bekleyen mesajı saklamak için küçük bir tablo (migration) gerekiyor.
- [ ] **Beklemede olan iki iş:** `feat/photo-convert-diagnostics` (foto dönüştürme tanı logları) ve aşırı en-boy oranlı görsellerin işlenmesi. İkisi de senin onayına kadar commit edilmedi.

## 4. Hukuk ve güvenlik (kod değil, senin sorumluluğun)

- [ ] **18+ kontrolü:** kullanıcı yaşını doğrulayan bir adım isteyip istemediğine karar ver.
- [ ] **`/terms` metnini bir hukukçuya göster.** Özellikle iade, kredi süresi ve yetişkin içerik maddeleri.
- [ ] **Star iade politikası:** harcanmış kredinin iadesi nasıl olsun? Telegram, Star iadelerini kullanıcı talebine göre yönetiyor.

## 5. Sunucu (VPS)

- [ ] **Resim klasörünü yedekle.** Üretilen fotoğraflar Docker `images` volume'unda (`/app/data/images`), veritabanı yedeğine girmiyor. 8 GB sunucuya geçerken ayrıca kopyalanmalı; `docker compose down -v` ASLA çalıştırma (resimleri siler). Web sitesi aynı resimleri gösterecekse ileride Cloudflare R2'ye (`IMAGE_STORAGE=r2`) geçmek gerekir.
- [ ] **Disk doluluğunu izle.** Resimler zamanla diski doldurur.
- [ ] **8 GB sunucuya geçiş listesi:** veritabanı yedeği, `.env` kopyası, resim klasörü kopyası, DNS/IP değişikliği varsa bot ayarı. Geçmeden önce Claude'dan liste iste.
- [ ] **Log seviyesini INFO yap.** DEBUG açıksa hem diski doldurur hem de gereksiz bilgi yazar.
- [ ] **Docker log döndürmeyi (rotation) aç.** Aksi halde loglar diski doldurur.
- [ ] **Düzenli veritabanı yedeği** ve geri yükleme denemesi.

## 6. Web sitesi ve API kararları

Claude'a şunları söylemen gerekiyor (`docs/PLATFORM_ARCHITECTURE_PLAN.md` açık sorular):

- [ ] Web girişi: Telegram Login, Google, e-posta/şifre. Hangileri ilk sürümde olsun?
- [ ] Blog dilleri: sadece TR/EN mi?
- [ ] Blog yazarları: sadece sen mi, başka editörler de olacak mı?
- [ ] Alan adları: site `peligrosa.app`, API `api.peligrosa.app` olarak onaylı mı?
- [ ] Kartlı ödeme sağlayıcısı (web paketleri ayrı fiyatlanır; Telegram Yıldızı sitede satılmaz) ve Cloudflare R2 hesabı.
- [ ] Deep link metinleri: karakter selamlarını (`characters/*.yaml` → `opening_messages`) ChatGPT/sen kendi seslerinize göre değiştirebilirsiniz.

## 7. Pazarlama (Faz 1)

- [ ] İlk kullanıcıları edinme planı: kanal, mesaj, hedef kitle.
- [ ] Fiyat sayfası veya bot içi tanıtım metni (paket isimleri: Starter, Pro, Premium, Diamond).

Not: karakterler, YAML'lar ve Xavira karakter ayarları ChatGPT/Gemini tarafında, bu listede yok.
