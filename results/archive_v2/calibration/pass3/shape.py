from locust import LoadTestShape
 
STAGES = [(30, 1), (60, 2), (90, 3), (120, 4), (150, 5), (180, 6), (210, 7), (240, 8), (270, 9), (300, 10), (330, 11), (360, 12), (390, 13), (420, 14), (450, 15), (480, 16), (510, 17), (540, 18), (570, 19), (600, 20), (630, 21), (660, 22), (690, 23), (720, 24)]  # (end_second, users)
SPAWN_RATE = 50
 
 
class BurstShape(LoadTestShape):
    def tick(self):
        t = self.get_run_time()
        for end, users in STAGES:
            if t < end:
                return users, SPAWN_RATE
        return None
