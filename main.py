import os
import time
import shutil
import hashlib
import subprocess
import requests
import json
import ctypes
import re
from datetime import datetime

LOCK_TTL_SEGUNDOS = 900

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PASTA_ENTRADA = r"C:\Users\vitor_dfz2to2\Documents\fotos"
PASTA_CLIENTES = r"C:\Users\vitor_dfz2to2\Documents\Ordem de servicos"  # <-- AJUSTE PARA A PASTA RAIZ DAS OS
PASTA_QUARENTENA = os.path.join(PASTA_ENTRADA, "QUARENTENA")
PASTA_PENDENTES = os.path.join(PASTA_ENTRADA, "PENDENTES")
ARQUIVO_DESTINOS = os.path.join(BASE_DIR, "dest.txt")
ARQUIVO_HISTORICO = os.path.join(BASE_DIR, "historico.txt")
IP_NOTIFICACAO = "https://192.168.2.129/noti_pasta_ARQ_servidor2"

for pasta in [PASTA_ENTRADA, PASTA_QUARENTENA, PASTA_PENDENTES]:
    if not os.path.exists(pasta):
        os.makedirs(pasta)

def atualizar_destinos():
    if not os.path.exists(PASTA_CLIENTES):
        print(f"[!] Pasta de clientes não encontrada: {PASTA_CLIENTES}")
        return

    caminhos_os = []
    for raiz, pastas, _ in os.walk(PASTA_CLIENTES):
        for pasta in pastas:
            if re.match(r'(?i)^os\.\d+', pasta):
                caminhos_os.append(os.path.join(raiz, pasta))

    with open(ARQUIVO_DESTINOS, 'w', encoding='utf-8') as f:
        for caminho in caminhos_os:
            f.write(caminho + "\n")

def buscar_destino_os(os_numero):
    if os_numero and os.path.exists(ARQUIVO_DESTINOS):
        with open(ARQUIVO_DESTINOS, 'r', encoding='utf-8') as f:
            for linha in f:
                linha_limpa = linha.strip().rstrip("\\/")
                padrao_busca = rf"(?:\\|/){re.escape(os_numero)}$"
                if re.search(padrao_busca, linha_limpa, re.IGNORECASE):
                    return linha_limpa
    return None

def calcular_hash_local(caminho_arquivo):
    sha256_hash = hashlib.sha256()
    with open(caminho_arquivo, "rb") as f:
        for byte_block in iter(lambda: f.read(4096), b""):
            sha256_hash.update(byte_block)
    return sha256_hash.hexdigest()

def enviar_alerta(titulo, tag, mensagem):
    headers = {"Priority": "5", "Tags": tag, "Title": titulo}
    try:
        requests.post(IP_NOTIFICACAO, data=mensagem, headers=headers, verify=False, timeout=3)
    except Exception:
        pass

def extrair_e_limpar_os(nome_midia):
    padrao = r'(?i)(?:os[-_.\s]*)?0*(\d+)'
    match = re.search(padrao, nome_midia)

    if match:
        numeros = match.group(1)
        os_oficial = f"OS.00{str(int(numeros))}"
        nome_limpo = re.sub(padrao, os_oficial, nome_midia, count=1)
        nome_limpo = nome_limpo.replace(" ", "-")
        return os_oficial, nome_limpo

    return None, nome_midia.replace(" ", "-")

def registrar_historico(os_numero, nome_arquivo, caminho_destino):
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    os_str = os_numero if os_numero else "SEM_OS"
    linha_log = f"[{agora}] OS: {os_str} | ARQUIVO: {nome_arquivo} | MOVIDO PARA: {caminho_destino}\n"
    try:
        with open(ARQUIVO_HISTORICO, 'a', encoding='utf-8') as f:
            f.write(linha_log)
    except Exception as e:
        print(f"[!] Erro ao gravar histórico: {e}")

def reprocessar_pendentes():
    pendentes = [
        f for f in os.listdir(PASTA_PENDENTES)
        if os.path.isfile(os.path.join(PASTA_PENDENTES, f))
        and not f.endswith('.sha256')
    ]

    if not pendentes:
        return

    atualizar_destinos()

    for nome_midia in pendentes:
        try:
            caminho_pendente = os.path.join(PASTA_PENDENTES, nome_midia)
            os_numero, os_limpa = extrair_e_limpar_os(nome_midia)
            pasta_destino = buscar_destino_os(os_numero)

            if pasta_destino:
                extensao = os_limpa.lower().split('.')[-1]
                pasta_fotos_final = os.path.join(pasta_destino, "FOTOS")
                if extensao != 'pdf' and not os.path.exists(pasta_fotos_final):
                    os.makedirs(pasta_fotos_final)

                pasta_alvo = pasta_fotos_final if extensao != 'pdf' else pasta_destino
                destino_final = os.path.join(pasta_alvo, os_limpa)
                shutil.move(caminho_pendente, destino_final)
                registrar_historico(os_numero, os_limpa, destino_final)
                print(f"[REPROCESSADO] {nome_midia} -> {destino_final}")
        except PermissionError:
            continue
        except Exception as e:
            print(f"[!] Erro ao reprocessar pendente {nome_midia}: {e}")
            
def processo_ativo_windows(pid):
    """Verifica via API nativa do Windows se o PID ainda está em execução."""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return False
    try:
        exit_code = ctypes.c_ulong()
        if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return exit_code.value == STILL_ACTIVE
        return False
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)

def adquirir_trava(lock_path):
    """Adquire trava atômica via os.mkdir, gravando PID e timestamp; recupera stale locks."""
    meta_path = os.path.join(lock_path, "owner.json")

    def gravar_metadados():
        dados = {
            "pid": os.getpid(),
            "timestamp": time.time(),
            "iso": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(dados, f)

    try:
        os.mkdir(lock_path)
        gravar_metadados()
        return True
    except FileExistsError:
        trava_orfa = False
        motivo = ""

        if os.path.exists(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    dados = json.load(f)
                pid_dono = dados.get("pid")
                idade = time.time() - dados.get("timestamp", 0)

                if pid_dono and not processo_ativo_windows(pid_dono):
                    trava_orfa = True
                    motivo = f"PID {pid_dono} inativo"
                elif idade > LOCK_TTL_SEGUNDOS:
                    trava_orfa = True
                    motivo = f"TTL expirado ({idade:.0f}s)"
            except Exception:
                # Arquivo de metadados corrompido ou incompleto: usa idade da pasta como fallback
                if (time.time() - os.path.getmtime(lock_path)) > LOCK_TTL_SEGUNDOS:
                    trava_orfa = True
                    motivo = "metadados ilegíveis e TTL expirado"
        else:
            if (time.time() - os.path.getmtime(lock_path)) > LOCK_TTL_SEGUNDOS:
                trava_orfa = True
                motivo = "sem metadados e TTL expirado"

        if trava_orfa:
            print(f"[STALE LOCK] Trava órfã detectada ({motivo}). Recuperando...")
            shutil.rmtree(lock_path, ignore_errors=True)
            try:
                os.mkdir(lock_path)
                gravar_metadados()
                return True
            except FileExistsError:
                return False

        return False

def liberar_trava(lock_path):
    if os.path.exists(lock_path):
        shutil.rmtree(lock_path, ignore_errors=True)            


def processar_arquivos():
    lock_path = os.path.join(PASTA_ENTRADA, "lock_dir")
    if not adquirir_trava(lock_path):
        print("[BLOQUEIO] Outra instância ativa detém a trava. Abortando ciclo...")
        return

    try:
        # Só processa mídias que já possuem o arquivo gatilho .sha256 criado pelo Node.js
        sidecars = [
            f for f in os.listdir(PASTA_ENTRADA)
            if f.endswith('.sha256') and os.path.isfile(os.path.join(PASTA_ENTRADA, f))
        ]

        if sidecars:
            atualizar_destinos()

        for sidecar in sidecars:
            try:
                caminho_sidecar = os.path.join(PASTA_ENTRADA, sidecar)
                nome_midia = sidecar[:-7]  # Remove '.sha256' do final
                caminho_midia = os.path.join(PASTA_ENTRADA, nome_midia)

                if not os.path.exists(caminho_midia):
                    continue

                with open(caminho_sidecar, 'r', encoding='utf-8') as f:
                    hash_esperado = f.read().strip()

                if hash_esperado != calcular_hash_local(caminho_midia):
                    print(f"[QUARENTENA] Bit-flip detetado em {nome_midia}.")
                    shutil.move(caminho_midia, os.path.join(PASTA_QUARENTENA, nome_midia))
                    shutil.move(caminho_sidecar, os.path.join(PASTA_QUARENTENA, sidecar))
                    enviar_alerta("ERRO--Arquivo Corrompido (Quarentena)", "rotating_light", nome_midia)
                    continue

                os_numero, os_limpa = extrair_e_limpar_os(nome_midia)
                extensao = os_limpa.lower().split('.')[-1]

                if extensao in ['mp4', 'mov', 'avi', 'mkv']:
                    cmd_ffprobe = [
                        'ffprobe', '-v', 'error', '-select_streams', 'v',
                        '-of', 'default=noprint_wrappers=1:nokey=1',
                        '-show_entries', 'stream=r_frame_rate', caminho_midia
                    ]
                    try:
                        saida_fps = subprocess.check_output(cmd_ffprobe).decode('utf-8').strip()
                        num, den = saida_fps.split('/')
                        fps = int(num) / int(den) if int(den) > 0 else int(num)

                        if fps > 30:
                            caminho_temp = os.path.join(PASTA_ENTRADA, f"temp_{nome_midia}")
                            assinatura_metadata = (
                                f"Rastreabilidade de Transporte. Hash Original Validado: {hash_esperado}. "
                                f"Triage: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
                            )

                            subprocess.run([
                                'ffmpeg', '-i', caminho_midia, '-r', '30', '-c:v', 'libx264',
                                '-preset', 'fast', '-crf', '23', '-c:a', 'copy',
                                '-metadata', f'comment={assinatura_metadata}',
                                caminho_temp, '-y', '-loglevel', 'error'
                            ])
                            os.replace(caminho_temp, caminho_midia)
                    except Exception as e:
                        print(f"[!] Erro ao processar framerate/metadados em {nome_midia}: {e}")

                pasta_destino = buscar_destino_os(os_numero)

                if not pasta_destino:
                    nome_erro = os_numero if os_numero else "SEM_OS"
                    enviar_alerta("ERRO--Destino/OS inexistente", "warning,man_shrugging", nome_erro)

                    destino_pendente = os.path.join(PASTA_PENDENTES, os_limpa)
                    shutil.move(caminho_midia, destino_pendente)
                    os.remove(caminho_sidecar)
                    registrar_historico(os_numero, os_limpa, destino_pendente)
                    print(f"[PENDENTE] {nome_midia} (OS: {nome_erro}) -> {destino_pendente}")
                else:
                    pasta_fotos_final = os.path.join(pasta_destino, "FOTOS")
                    if extensao != 'pdf' and not os.path.exists(pasta_fotos_final):
                        os.makedirs(pasta_fotos_final)

                    pasta_alvo = pasta_fotos_final if extensao != 'pdf' else pasta_destino
                    destino_final = os.path.join(pasta_alvo, os_limpa)
                    shutil.move(caminho_midia, destino_final)
                    os.remove(caminho_sidecar)
                    registrar_historico(os_numero, os_limpa, destino_final)
                    print(f"[OK] {nome_midia} -> {destino_final}")

            except PermissionError as e:
                print(f"[AGUARDANDO] Arquivo em uso ({sidecar}): {e}")
                continue
            except Exception as e:
                print(f"[!] Erro inesperado no arquivo {sidecar}: {e}")
                continue

        reprocessar_pendentes()

    finally:
        liberar_trava(lock_path)
        
        
if __name__ == "__main__":
    print(f"🚀 Motor Python iniciado. Monitorando: {PASTA_ENTRADA}")
    print(f"📂 Mapeando OS em: {PASTA_CLIENTES}")
    atualizar_destinos()
    while True:
        processar_arquivos()
        time.sleep(2)