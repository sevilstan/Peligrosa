# Tolga'nın yapacakları

Kod tarafını Claude yapıyor; aşağıdakiler senin kararın, hesabın veya sunucun gerektiriyor.
Bir madde bitince `[x]` yap. Son güncelleme: 2026-12-01.

## 1. Hemen (para ve canlı sistem)

- [ ] **Roleplay bakiyesini yükle.** Son görülen bakiye çok düşüktü ($0.38). Bitince tüm sohbetler durur.
- [ ] **PR #59'u incele ve merge et** (varsayılan olarak giyinik fotoğraf).
- [ ] **PR #60'ı incele ve merge et** (fiyatlar, isimli paketler, maliyet raporu).
- [ ] **VPS `.env` dosyasını güncelle.** `.env` değerleri kod varsayılanlarını ezer; merge tek başına fiyatı değiştirmez:
  ```
  IMAGE_COST=100
  ART_COST=100
  MESSAGE_COST=5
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
- [ ] **Grup fiyatları:** `GROUP_MESSAGE_COST=2` ve `GROUP_CREATE_COST=50` 5 kredilik mesajla tutarsız. Yeni değerlere karar ver.

## 3. Sıradaki PR'lar için onay

- [ ] **Yıldızla tek seferlik ödeme** (kredisi yoksa foto için 100⭐, mesaj için 10⭐, kredi yüklemeden). Plan hazırlanacak. Bekleyen mesajı saklamak için küçük bir tablo (migration) gerekiyor.
- [ ] **Beklemede olan iki iş:** `feat/photo-convert-diagnostics` (foto dönüştürme tanı logları) ve aşırı en-boy oranlı görsellerin işlenmesi. İkisi de senin onayına kadar commit edilmedi.

## 4. Hukuk ve güvenlik (kod değil, senin sorumluluğun)

- [ ] **18+ kontrolü:** kullanıcı yaşını doğrulayan bir adım isteyip istemediğine karar ver.
- [ ] **`/terms` metnini bir hukukçuya göster.** Özellikle iade, kredi süresi ve yetişkin içerik maddeleri.
- [ ] **Star iade politikası:** harcanmış kredinin iadesi nasıl olsun? Telegram, Star iadelerini kullanıcı talebine göre yönetiyor.

## 5. Sunucu (VPS)

- [ ] **8 GB sunucuya geçiş listesi:** veritabanı yedeği, `.env` kopyası, resim klasörü kopyası, DNS/IP değişikliği varsa bot ayarı. Geçmeden önce Claude'dan liste iste.
- [ ] **Log seviyesini INFO yap.** DEBUG açıksa hem diski doldurur hem de gereksiz bilgi yazar.
- [ ] **Docker log döndürmeyi (rotation) aç.** Aksi halde loglar diski doldurur.
- [ ] **Düzenli veritabanı yedeği** ve geri yükleme denemesi.

## 6. Karakter ve içerik (ChatGPT/Gemini tarafı)

- [ ] **Xavira karakterlerini `realistic-v2` modeliyle kur** ve `framing` ayarlarını kontrol et. Model Xavira'da karakter başına seçiliyor, bizim kodumuz görmüyor.
- [ ] **Karakter YAML'larını güncelle.** Pozlar için Xavira'nın listesine bak, bilinmeyen poz anahtarı 400 döndürüyor.
- [ ] **Xavira'dan gelen maillere yanıt ver** (kol kayması gibi görsel hataları onlara bildir).

## 7. Pazarlama (Faz 1)

- [ ] İlk kullanıcıları edinme planı: kanal, mesaj, hedef kitle.
- [ ] Fiyat sayfası veya bot içi tanıtım metni (paket isimleri: Starter, Pro, Premium, Diamond).
