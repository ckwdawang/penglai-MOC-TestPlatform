import paramiko


def run_test():
    host = ("192.168.1.12"
            ""
            "")
    user = "root"
    passwd = "${ssh_pass}"
    port = 22

    try:
        # 1. 创建 Transport 对象
        transport = paramiko.Transport((host, port))

        # 2. 手动设置 kex 算法列表，包含 Dropbear 支持的旧算法
        transport.kex = [
            'diffie-hellman-group14-sha1',
            'diffie-hellman-group1-sha1'  # 可选，保险
        ]

        # 3. 启动客户端
        transport.start_client(timeout=15)

        # 4. 使用密码认证
        transport.auth_password(username=user, password=passwd)

        # 5. 打开会话执行命令
        session = transport.open_session()
        session.exec_command("cat /etc/bmc-release")

        stdout = session.makefile('r', -1)
        stderr = session.makefile_stderr('r', -1)
        out = stdout.read().decode()
        err = stderr.read().decode()

        session.close()
        transport.close()

        # 6. 判断操作系统（注意：BMC 大概率不是 Ubuntu，此处需按实际情况调整）
        expected = "01"  # 根据你的 BMC 实际 OS 修改
        if expected not in out:
            return "FAIL", f"远程主机不是 {expected}"
        return "PASS", "NA"

    except Exception as e:
        return "FAIL", str(e)


if __name__ == '__main__':
    status, msg = run_test()
    print(f'Result: {status}, Message: {msg}')